"""
data_extraction.py — camada de extração crua (padrão DLE).

Conecta ao Google Sheets via service account (chave JSON) e expõe os dados
BRUTOS das abas. Sem regra de negócio aqui — a transformação fica em
data_processing.py.

Esquema compartilhado com o app em Apps Script:
  Envios   -> data | tipo | destino | total
  Usuarios -> usuario | senha_hash | salt | destino | nome | perfil | ativo | criado_em
"""

from __future__ import annotations

import glob
import os
import sys
import threading
from datetime import datetime

import gspread
import streamlit as st
from google.oauth2.service_account import Credentials

# Abas.
ABA_ENVIOS = "Envios"
ABA_USUARIOS = "Usuarios"
ABA_DEVOLUCOES = "Devolucoes"
ABA_DEV_ITENS = "Devolucoes_Itens"
ABA_COBRANCAS = "Cobrancas"
ABA_CONFIG = "Config"
ABA_CHAMADOS = "Chamados"
ABA_ALERTAS = "Alertas"
ABA_EMAILS = "Emails"
CAB_ALERTAS = ["data", "destino", "situacao", "dias_sem_devolver", "pendente", "email", "enviado_por"]
# Histórico dos e-mails de pendência/resumo enviados pelo portal (um por envio).
CAB_EMAILS = ["data", "tipo", "destino", "competencia", "para", "cc", "assunto", "itens", "valor", "enviado_por"]

CAB_ENVIOS = ["DATA", "tipo", "destino", "total"]
CAB_USUARIOS = [
    "usuario",
    "senha_hash",
    "salt",
    "destino",
    "nome",
    "perfil",
    "ativo",
    "criado_em",
    "email",
    "primeiro_acesso",
    "codigo_recuperacao_hash",
    "codigo_expira_em",
]
CAB_CONFIG = ["chave", "valor"]
CAB_DEVOLUCOES = [
    "id", "token", "data_criacao", "usuario", "destino", "status",
    "total_declarado", "total_recebido", "data_recebimento", "recebido_por", "obs",
    "placa", "local_devolucao", "competencia",
]
CAB_DEV_ITENS = ["id_devolucao", "tipo", "qtd_declarada", "qtd_recebida"]
CAB_COBRANCAS = ["id", "data", "competencia", "destino", "tipo", "qtd", "prazo_dias", "gerado_por"]
CAB_CHAMADOS = ["numero", "data", "nome", "email", "base", "origem", "mensagem", "anexos",
                "respondido_em", "respondido_por",
                # Gravadas pelo script do Gmail (K) e pelo portal (L): o Leve escreveu de novo
                # depois da resposta, e quando essa nova mensagem foi dada como resolvida.
                "nova_msg_em", "nova_msg_vista_em"]

# Os chamados continuam a contagem dos que chegaram por e-mail antes da aba
# Chamados existir (~416 no Gmail até 30/11/2026). Ajustável pela chave
# "chamado_inicial" na aba Config.
CHAMADO_INICIAL = 417
_CHAMADO_LOCK = threading.Lock()

_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]

# Lock do processo para proteger o trecho "ler maior ID -> gravar nova devolução".
# O cache do Streamlit não participa da geração do ID.
_DEVOLUCAO_ID_LOCK = threading.Lock()

# Versão de cada aba (no processo). É incrementada sempre que o cache de uma
# aba é limpo; as camadas de processamento usam esse número como chave de
# cache, então um DataFrame já processado é descartado assim que a aba muda.
_VERSOES = {"envios": 0, "usuarios": 0, "devolucoes": 0, "itens": 0, "cobrancas": 0, "config": 0, "chamados": 0,
            "alertas": 0, "emails": 0}
# A aba Envios é colada à mão e tem ~100 mil linhas: relê-la custa alguns
# segundos. Fica 30 min em cache (com 6 h, envios colados durante o dia
# demoravam a aparecer e o portal divergia dos e-mails). Para ver na hora,
# use o botão "Atualizar dados".
TTL_ENVIOS = 30 * 60
# Abas pequenas. Toda gravação feita pelo portal já limpa o cache da aba
# (limpar_cache), então o TTL só importa para edições feitas direto na planilha.
TTL_ABAS = 600

# Abas pequenas lidas juntas numa única chamada à API (≈0,7 s em vez de ≈4 s
# lendo uma a uma, porque cada leitura isolada custa 2 chamadas).
_ABAS_LOTE = ("Usuarios", "Devolucoes", "Devolucoes_Itens", "Cobrancas", "Config")

# Referências das abas já abertas: ss.worksheet() faz uma chamada à API
# (~0,35 s) toda vez que é usada.
_WS_CACHE: dict[str, gspread.Worksheet] = {}
_WS_LOCK = threading.Lock()


def versao(*abas: str) -> tuple:
    """Chave de cache que muda quando qualquer uma das abas é invalidada."""
    return tuple(_VERSOES.get(a, 0) for a in abas)


def _achar_json_local() -> str | None:
    """Procura um arquivo .json de service account na pasta do projeto."""
    base = os.path.dirname(os.path.abspath(__file__))
    try:
        cfg = st.secrets.get("app", {}).get("service_account_file")
    except Exception:  # noqa: BLE001
        cfg = None
    candidatos = []
    if cfg:
        candidatos.append(cfg if os.path.isabs(cfg) else os.path.join(base, cfg))
    if os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        candidatos.append(os.environ["GOOGLE_APPLICATION_CREDENTIALS"])
    candidatos += sorted(glob.glob(os.path.join(base, "*.json")))
    for c in candidatos:
        if c and os.path.isfile(c):
            return c
    return None


def _secrets_validos() -> bool:
    """True se [gcp_service_account] tem uma private_key que parece real."""
    try:
        pk = st.secrets["gcp_service_account"].get("private_key", "")
    except Exception:  # noqa: BLE001
        return False
    return "BEGIN PRIVATE KEY" in pk and len(pk) > 500


@st.cache_resource(show_spinner=False)
def _cliente() -> gspread.Client:
    """Autentica via [gcp_service_account] do secrets OU via arquivo .json local."""
    if _secrets_validos():
        info = dict(st.secrets["gcp_service_account"])
        # Corrige "\\n" literais (erro comum ao colar). Seguro: PEM não contém "\\n".
        info["private_key"] = info["private_key"].replace("\\n", "\n")
        creds = Credentials.from_service_account_info(info, scopes=_SCOPES)
        return gspread.authorize(creds)

    caminho = _achar_json_local()
    if caminho:
        creds = Credentials.from_service_account_file(caminho, scopes=_SCOPES)
        return gspread.authorize(creds)

    raise RuntimeError(
        "Credenciais não encontradas. Coloque o arquivo .json da service account "
        "nesta pasta (STREAMLIT/) OU preencha [gcp_service_account] no "
        ".streamlit/secrets.toml com os dados reais da chave."
    )


def _spreadsheet_id() -> str:
    sid = ""
    try:
        sid = st.secrets["app"].get("spreadsheet_id", "")
    except Exception:  # noqa: BLE001
        sid = ""
    sid = (sid or os.environ.get("SPREADSHEET_ID", "")).strip()
    if not sid or sid.startswith("COLE_AQUI"):
        raise RuntimeError(
            "spreadsheet_id não configurado. Defina [app].spreadsheet_id no "
            ".streamlit/secrets.toml (o ID fica na URL da planilha, entre /d/ e /edit)."
        )
    return sid


@st.cache_resource(show_spinner=False)
def _planilha() -> gspread.Spreadsheet:
    """Abre a planilha pelo ID configurado."""
    return _cliente().open_by_key(_spreadsheet_id())


def _aba(nome: str, cabecalho: list[str]) -> gspread.Worksheet:
    """Retorna a aba (reaproveitando a referência), criando-a se não existir."""
    ws = _WS_CACHE.get(nome)
    if ws is not None:
        return ws
    with _WS_LOCK:
        ws = _WS_CACHE.get(nome)
        if ws is not None:
            return ws
        ss = _planilha()
        try:
            ws = ss.worksheet(nome)
        except gspread.WorksheetNotFound:
            ws = ss.add_worksheet(title=nome, rows=100, cols=max(4, len(cabecalho)))
            ws.append_row(cabecalho)
        _WS_CACHE[nome] = ws
        return ws


_CABECALHOS_LOTE = {
    "Usuarios": CAB_USUARIOS,
    "Devolucoes": CAB_DEVOLUCOES,
    "Devolucoes_Itens": CAB_DEV_ITENS,
    "Cobrancas": CAB_COBRANCAS,
    "Config": CAB_CONFIG,
}


@st.cache_data(ttl=TTL_ABAS, show_spinner=False)
def _ler_lote() -> dict[str, list[list[str]]]:
    """Lê as abas pequenas numa única chamada (mesmos valores de get_all_values)."""
    try:
        resp = _planilha().values_batch_get([f"'{n}'" for n in _ABAS_LOTE])
        faixas = resp.get("valueRanges", [])
        if len(faixas) == len(_ABAS_LOTE):
            return {n: f.get("values", []) for n, f in zip(_ABAS_LOTE, faixas)}
    except gspread.exceptions.APIError:
        pass  # ex.: aba ainda não existe — cai na leitura uma a uma (que a cria)
    return {n: _aba(n, _CABECALHOS_LOTE[n]).get_all_values() for n in _ABAS_LOTE}


def _valores(nome: str) -> list[list[str]]:
    return _ler_lote()[nome]


# ---------------------------------------------------------------------------
# Leitura (crua) — cacheada para reduzir chamadas à API do Google Sheets
# ---------------------------------------------------------------------------

@st.cache_data(ttl=TTL_ENVIOS, show_spinner=False)
def ler_envios_colunas() -> dict[str, list]:
    """Lê a aba Envios (colunas A:E) em formato colunar.

    Colunar (listas) em vez de lista de dicts: o st.cache_data copia o valor
    a cada acesso, e copiar 100 mil dicts era um dos gargalos do portal.
    Lê só A:E em vez da grade inteira (a aba tem 26 colunas e 200 mil linhas).
    """
    ws = _aba(ABA_ENVIOS, CAB_ENVIOS)
    valores = ws.get_values("A:E")
    cols = {"data": [], "tipo": [], "destino": [], "total": [], "origem": []}
    for i, row in enumerate(valores):
        if i == 0 or not any(row):
            continue
        row = (list(row) + ["", "", "", "", ""])[:5]
        cols["data"].append(str(row[0]).strip())
        cols["tipo"].append(str(row[1]).strip())
        cols["destino"].append(str(row[2]).strip())
        cols["total"].append(_num(row[3]))
        cols["origem"].append(str(row[4]).strip())
    return cols


ABA_SO_SACAS = "Auditoria G/P"


@st.cache_data(ttl=TTL_ABAS, show_spinner=False)
def ler_bases_so_sacas() -> list[str]:
    """Siglas da aba "Auditoria G/P" (bases Leve que recebem só sacas).

    Lê só a coluna A, a partir da linha de cabeçalho "Sigla". Não cria a aba:
    se ela não existir, devolve lista vazia (a regra simplesmente não se aplica).
    """
    import re

    try:
        valores = _planilha().worksheet(ABA_SO_SACAS).get_values("A:A")
    except Exception:  # noqa: BLE001
        return []
    siglas, achou_cab = [], False
    for row in valores:
        v = re.sub(r"\s+", "", str(row[0] if row else "")).upper()
        if not achou_cab:
            achou_cab = v == "SIGLA"
            continue
        if re.fullmatch(r"[A-Z0-9]{2,5}", v) and v not in siglas:
            siglas.append(v)
    return siglas


def ler_envios() -> list[dict]:
    """Compatibilidade: envios como lista de dicts (data, tipo, destino, total)."""
    c = ler_envios_colunas()
    return [
        {"data": d, "tipo": t, "destino": de, "total": q}
        for d, t, de, q in zip(c["data"], c["tipo"], c["destino"], c["total"])
    ]


@st.cache_data(ttl=TTL_ABAS, show_spinner=False)
def ler_usuarios() -> list[dict]:
    """Lê todos os usuários (inclui hash/salt — uso interno)."""
    valores = _valores(ABA_USUARIOS)
    linhas = []
    for i, row in enumerate(valores):
        if i == 0 or not any(row):
            continue
        row = (row + [""] * 12)[:12]
        linhas.append(
            {
                "linha": i + 1,
                "usuario": str(row[0]).strip().lower(),
                "senha_hash": str(row[1]).strip(),
                "salt": str(row[2]).strip(),
                "destino": str(row[3]).strip(),
                "nome": str(row[4]).strip(),
                "perfil": (str(row[5]).strip().lower() or "operacao"),
                "ativo": str(row[6]).strip().lower() in ("true", "1", "sim", "verdadeiro"),
                "email": str(row[8]).strip(),
                "primeiro_acesso": str(row[9]).strip().lower() in (
                    "true", "1", "sim", "verdadeiro"
                ),
                "codigo_recuperacao_hash": str(row[10]).strip(),
                "codigo_expira_em": str(row[11]).strip(),
            }
        )
    return linhas


@st.cache_data(ttl=TTL_ABAS, show_spinner=False)
def ler_devolucoes() -> list[dict]:
    """Lê os cabeçalhos de devolução."""
    valores = _valores(ABA_DEVOLUCOES)
    linhas = []
    for i, row in enumerate(valores):
        if i == 0 or not any(row):
            continue
        row = (row + [""] * len(CAB_DEVOLUCOES))[: len(CAB_DEVOLUCOES)]
        d = dict(zip(CAB_DEVOLUCOES, row))
        d["linha"] = i + 1
        linhas.append(d)
    return linhas


@st.cache_data(ttl=TTL_ABAS, show_spinner=False)
def ler_dev_itens() -> list[dict]:
    """Lê os itens de devolução."""
    valores = _valores(ABA_DEV_ITENS)
    linhas = []
    for i, row in enumerate(valores):
        if i == 0 or not any(row):
            continue
        row = (row + [""] * 4)[:4]
        linhas.append(
            {
                "linha": i + 1,
                "id_devolucao": str(row[0]).strip(),
                "tipo": str(row[1]).strip().upper(),
                "qtd_declarada": _num(row[2]),
                "qtd_recebida": _num(row[3]) if str(row[3]).strip() != "" else None,
            }
        )
    return linhas


def _num(v) -> float:
    try:
        return float(str(v).replace(".", "").replace(",", ".")) if str(v).strip() != "" else 0
    except ValueError:
        return 0


def _proximo_codigo_devolucao_sem_cache() -> str:
    """Calcula o próximo DEV-AAAA-NNNNNN lendo diretamente o Sheets."""
    ano = datetime.now().year
    prefixo = f"DEV-{ano}-"

    ws = _aba(ABA_DEVOLUCOES, CAB_DEVOLUCOES)
    valores = ws.get_all_values()

    maior = 0
    for row in valores[1:]:
        if not row:
            continue
        id_dev = str(row[0]).strip() if len(row) > 0 else ""
        if not id_dev.startswith(prefixo):
            continue
        try:
            numero = int(id_dev[len(prefixo):])
        except (TypeError, ValueError):
            continue
        maior = max(maior, numero)

    return f"{prefixo}{maior + 1:06d}"


def _id_devolucao_existe(id_dev: str) -> bool:
    """Confere diretamente na planilha se o ID já foi gravado."""
    ws = _aba(ABA_DEVOLUCOES, CAB_DEVOLUCOES)
    valores = ws.get_all_values()
    return any(
        row and str(row[0]).strip() == str(id_dev).strip()
        for row in valores[1:]
    )


def proximo_codigo_devolucao() -> str:
    """Gera um próximo ID sem usar o cache de devoluções.

    A gravação final também valida o ID novamente, pois apenas calcular o
    próximo número não é suficiente quando duas sessões registram ao mesmo
    tempo.
    """
    with _DEVOLUCAO_ID_LOCK:
        return _proximo_codigo_devolucao_sem_cache()


def criar_devolucao(dev: dict, itens: list[dict]):
    """Grava uma nova devolução garantindo ID único e itens vinculados a ele."""
    ws = _aba(ABA_DEVOLUCOES, CAB_DEVOLUCOES)
    wsi = _aba(ABA_DEV_ITENS, CAB_DEV_ITENS)

    # A geração e a gravação ficam protegidas pelo mesmo lock.
    # Isso evita que duas sessões leiam o mesmo maior ID e gravem o mesmo próximo ID.
    with _DEVOLUCAO_ID_LOCK:
        id_dev = str(dev.get("id", "")).strip()

        # Se a tela já recebeu um ID calculado anteriormente e outra sessão
        # gravou esse mesmo número antes desta gravação, gere outro agora.
        if not id_dev or _id_devolucao_existe(id_dev):
            id_dev = _proximo_codigo_devolucao_sem_cache()

        # Atualiza o objeto usado pelo chamador e, principalmente, usa o mesmo
        # ID no cabeçalho e em TODOS os itens desta devolução.
        dev["id"] = id_dev

        def _texto_seguro(v):
            # Texto livre que começa com = + - @ viraria fórmula (ex.: obs "+ 31 SACAS" -> #ERROR!).
            s = v if isinstance(v, str) else None
            return "'" + s if s and s[:1] in ("=", "+", "-", "@") else v

        ws.append_row(
            [_texto_seguro(dev.get(c, "")) if c in ("obs", "usuario", "placa") else dev.get(c, "")
             for c in CAB_DEVOLUCOES],
            value_input_option="USER_ENTERED",
        )

        rows = [
            [id_dev, it["tipo"], it["qtd_declarada"], it.get("qtd_recebida", "")]
            for it in itens
        ]
        if rows:
            wsi.append_rows(rows, value_input_option="USER_ENTERED")

    limpar_cache("devolucoes", "itens")
    return id_dev


def _col(cab, nome) -> int:
    return cab.index(nome) + 1


def atualizar_devolucao(id_dev: str, campos: dict):
    """Atualiza colunas do cabeçalho de uma devolução pelo id."""
    ws = _aba(ABA_DEVOLUCOES, CAB_DEVOLUCOES)
    valores = ws.get_all_values()
    for i, row in enumerate(valores):
        if i == 0:
            continue
        if row and str(row[0]).strip() == id_dev:
            for nome, val in campos.items():
                ws.update_cell(i + 1, _col(CAB_DEVOLUCOES, nome), val)
            break
    limpar_cache("devolucoes")


def atualizar_itens_recebidos(id_dev: str, recebidos: dict):
    """Grava qtd_recebida por tipo (dict tipo->qtd) nos itens da devolução."""
    ws = _aba(ABA_DEV_ITENS, CAB_DEV_ITENS)
    valores = ws.get_all_values()
    for i, row in enumerate(valores):
        if i == 0 or not row:
            continue
        if str(row[0]).strip() == id_dev:
            tipo = str(row[1]).strip().upper() if len(row) > 1 else ""
            if tipo in recebidos:
                ws.update_cell(i + 1, 4, recebidos[tipo])
    limpar_cache("itens")


def registrar_recebimento(id_dev: str, recebidos: dict, campos: dict) -> None:
    """Grava um recebimento inteiro com 2 chamadas à API (antes eram 9).

    1 leitura leve: só as colunas de ID (Devolucoes!A e Devolucoes_Itens!A:B),
      para achar as linhas;
    1 gravação: o cabeçalho (status, total, data, quem) e a qtd_recebida de
      cada insumo, tudo no mesmo values_batch_update.
    Cada chamada à planilha (pesada, com fórmulas) custa alguns segundos;
    gravar célula a célula deixava o recebimento passando de 1 minuto.
    """
    from gspread.utils import rowcol_to_a1

    ss = _planilha()
    resp = ss.values_batch_get([f"'{ABA_DEVOLUCOES}'!A:A", f"'{ABA_DEV_ITENS}'!A:B"])
    faixas = resp.get("valueRanges", [])
    ids_dev = faixas[0].get("values", []) if len(faixas) > 0 else []
    ids_itens = faixas[1].get("values", []) if len(faixas) > 1 else []

    linha_dev = next((i + 1 for i, r in enumerate(ids_dev)
                      if i > 0 and r and str(r[0]).strip() == id_dev), None)
    if linha_dev is None:
        raise ValueError(f"Devolução {id_dev} não encontrada na planilha.")

    dados_upd = [
        {"range": f"'{ABA_DEVOLUCOES}'!{rowcol_to_a1(linha_dev, _col(CAB_DEVOLUCOES, nome))}", "values": [[val]]}
        for nome, val in campos.items()
    ]
    col_qtd = _col(CAB_DEV_ITENS, "qtd_recebida")
    for i, r in enumerate(ids_itens):
        if i == 0 or not r or str(r[0]).strip() != id_dev:
            continue
        tipo = str(r[1]).strip().upper() if len(r) > 1 else ""
        if tipo in recebidos:
            dados_upd.append({"range": f"'{ABA_DEV_ITENS}'!{rowcol_to_a1(i + 1, col_qtd)}",
                              "values": [[recebidos[tipo]]]})

    ss.values_batch_update({"valueInputOption": "USER_ENTERED", "data": dados_upd})
    limpar_cache("devolucoes", "itens")


@st.cache_data(ttl=TTL_ABAS, show_spinner=False)
def ler_cobrancas() -> list[dict]:
    """Lê as cobranças registradas (itens já baixados por cobrança)."""
    valores = _valores(ABA_COBRANCAS)
    linhas = []
    for i, row in enumerate(valores):
        if i == 0 or not any(row):
            continue
        row = (row + [""] * len(CAB_COBRANCAS))[: len(CAB_COBRANCAS)]
        d = dict(zip(CAB_COBRANCAS, row))
        d["qtd"] = _num(d.get("qtd"))
        linhas.append(d)
    return linhas


def registrar_cobrancas(rows: list[dict]):
    """Grava linhas de cobrança (uma por destino×tipo). Cada linha dá baixa."""
    if not rows:
        return
    ws = _aba(ABA_COBRANCAS, CAB_COBRANCAS)
    ws.append_rows(
        [[r.get(c, "") for c in CAB_COBRANCAS] for r in rows],
        value_input_option="USER_ENTERED",
    )
    limpar_cache("cobrancas")


def _num_chamado(v) -> int:
    dig = "".join(ch for ch in str(v or "") if ch.isdigit())
    return int(dig) if dig else 0


def _ultimo_chamado_registrado() -> int:
    """Último número de chamado já usado (chave "ultimo_chamado" da Config, lida sem cache).

    Guardado à parte da aba Chamados: se linhas forem apagadas da aba, o número
    não volta a ser usado (antes isso gerou dois CH-00206).
    """
    try:
        for row in _aba(ABA_CONFIG, CAB_CONFIG).get_all_values()[1:]:
            if row and str(row[0]).strip() == "ultimo_chamado":
                return _num_chamado(row[1] if len(row) > 1 else "")
    except Exception:  # noqa: BLE001
        pass
    return 0


def proximo_numero_chamado() -> int:
    """Próximo número sequencial de chamado (lido sem cache, direto da aba e da Config)."""
    ws = _aba(ABA_CHAMADOS, CAB_CHAMADOS)
    usados = [_num_chamado(v) for v in ws.col_values(1)[1:]]
    maior = max(usados + [_ultimo_chamado_registrado()], default=0)
    try:
        inicial = int(str(get_config().get("chamado_inicial", "") or CHAMADO_INICIAL))
    except ValueError:
        inicial = CHAMADO_INICIAL
    return max(maior + 1, inicial)


@st.cache_data(ttl=TTL_ABAS, show_spinner=False)
def ler_chamados() -> list[dict]:
    """Chamados registrados (aba Chamados), para o indicador."""
    valores = _aba(ABA_CHAMADOS, CAB_CHAMADOS).get_all_values()
    linhas = []
    for i, row in enumerate(valores):
        if i == 0 or not any(row):
            continue
        row = (row + [""] * len(CAB_CHAMADOS))[: len(CAB_CHAMADOS)]
        linhas.append(dict(zip(CAB_CHAMADOS, [str(c).strip() for c in row])))
    return linhas


@st.cache_data(ttl=TTL_ABAS, show_spinner=False)
def ler_alertas() -> list[dict]:
    """Alertas de devolução enviados às bases (aba Alertas)."""
    valores = _aba(ABA_ALERTAS, CAB_ALERTAS).get_all_values()
    linhas = []
    for i, row in enumerate(valores):
        if i == 0 or not any(row):
            continue
        row = (row + [""] * len(CAB_ALERTAS))[: len(CAB_ALERTAS)]
        linhas.append(dict(zip(CAB_ALERTAS, [str(c).strip() for c in row])))
    return linhas


def registrar_alerta(alerta: dict) -> None:
    ws = _aba(ABA_ALERTAS, CAB_ALERTAS)
    ws.append_row([alerta.get(c, "") for c in CAB_ALERTAS], value_input_option="RAW")
    limpar_cache("alertas")


@st.cache_data(ttl=TTL_ABAS, show_spinner=False)
def ler_emails() -> list[dict]:
    """E-mails de pendência/resumo enviados pelo portal (aba Emails)."""
    valores = _aba(ABA_EMAILS, CAB_EMAILS).get_all_values()
    linhas = []
    for i, row in enumerate(valores):
        if i == 0 or not any(row):
            continue
        row = (row + [""] * len(CAB_EMAILS))[: len(CAB_EMAILS)]
        linhas.append(dict(zip(CAB_EMAILS, [str(c).strip() for c in row])))
    return linhas


def registrar_emails(registros: list[dict]) -> None:
    """Grava os e-mails enviados (um por linha) numa única chamada à API."""
    if not registros:
        return
    ws = _aba(ABA_EMAILS, CAB_EMAILS)
    ws.append_rows([[r.get(c, "") for c in CAB_EMAILS] for r in registros], value_input_option="RAW")
    limpar_cache("emails")


def marcar_chamado_respondido(numero: str, quando: str, quem: str) -> bool:
    """Marcação manual no portal.

    - Sem resposta ainda: grava respondido_em / respondido_por.
    - Já respondido, mas com nova mensagem do Leve: limpa a nova mensagem e grava
      nova_msg_vista_em (o script do Gmail só reabre se o Leve escrever de novo depois).
    Não sobrescreve a primeira resposta já registrada (o tempo de resposta não muda).
    """
    from gspread.utils import rowcol_to_a1

    ws = _aba(ABA_CHAMADOS, CAB_CHAMADOS)
    ss = _planilha()
    col_em = _col(CAB_CHAMADOS, "respondido_em")
    col_nova = _col(CAB_CHAMADOS, "nova_msg_em")
    faixa = f"'{ABA_CHAMADOS}'!A:{rowcol_to_a1(1, col_nova + 1)[:-1]}"
    linhas = ss.values_get(faixa).get("values", [])
    for i, r in enumerate(linhas):
        if i and r and str(r[0]).strip() == numero:
            r = list(r) + [""] * (col_nova + 1 - len(r))
            if not str(r[col_em - 1]).strip():
                dados_upd = [{"range": f"'{ABA_CHAMADOS}'!{rowcol_to_a1(i + 1, col_em)}", "values": [[quando, quem]]}]
            elif str(r[col_nova - 1]).strip():
                dados_upd = [{"range": f"'{ABA_CHAMADOS}'!{rowcol_to_a1(i + 1, col_nova)}", "values": [["", quando]]}]
            else:
                return False  # já respondido e sem nova mensagem
            ss.values_batch_update({"valueInputOption": "RAW", "data": dados_upd})
            limpar_cache("chamados")
            return True
    del ws
    return False


def registrar_chamado(chamado: dict, enviar) -> tuple[bool, str, str]:
    """Reserva o próximo número, chama `enviar(numero)` e grava o chamado na aba.

    O lock evita que duas aberturas simultâneas (no mesmo servidor) peguem o
    mesmo número. Só grava a linha se o e-mail saiu.
    """
    import time as _time

    with _CHAMADO_LOCK:
        n = proximo_numero_chamado()
        numero = f"CH-{n:05d}"
        ok, msg = enviar(numero)
        if ok:
            # O número saiu no e-mail: fica reservado mesmo que a linha suma da aba depois.
            try:
                set_config({"ultimo_chamado": n})
            except Exception as e:  # noqa: BLE001
                print(f"[chamados] não gravou ultimo_chamado={n}: {e}", file=sys.stderr)
            linha = [numero] + [chamado.get(c, "") for c in CAB_CHAMADOS[1:]]
            for tentativa in range(3):  # o e-mail já saiu: insiste para não perder o registro
                try:
                    _aba(ABA_CHAMADOS, CAB_CHAMADOS).append_row(linha, value_input_option="RAW")
                    break
                except Exception as e:  # noqa: BLE001
                    print(f"[chamados] falha ao gravar {numero} (tentativa {tentativa + 1}): {e}", file=sys.stderr)
                    _time.sleep(1.5 * (tentativa + 1))
            limpar_cache("chamados")
    return ok, msg, numero


def competencia_ja_fechada(competencia: str) -> bool:
    """True se já existe cobrança registrada para a competência."""
    return any(str(c.get("competencia", "")) == competencia for c in ler_cobrancas())


# ---------------------------------------------------------------------------
# Configuração (chave/valor) — usada para o SMTP de e-mail
# ---------------------------------------------------------------------------

@st.cache_data(ttl=TTL_ABAS, show_spinner=False)
def get_config() -> dict:
    """Lê a aba Config como dicionário chave->valor."""
    valores = _valores(ABA_CONFIG)
    cfg = {}
    for i, row in enumerate(valores):
        if i == 0 or not any(row):
            continue
        row = (row + ["", ""])[:2]
        chave = str(row[0]).strip()
        if chave:
            cfg[chave] = str(row[1])
    return cfg


def set_config(novos: dict):
    """Grava/atualiza chaves na aba Config (upsert por chave)."""
    ws = _aba(ABA_CONFIG, CAB_CONFIG)
    valores = ws.get_all_values()
    linha_por_chave = {}
    for i, row in enumerate(valores):
        if i == 0 or not row:
            continue
        if row[0]:
            linha_por_chave[str(row[0]).strip()] = i + 1
    for chave, valor in novos.items():
        if chave in linha_por_chave:
            ws.update_cell(linha_por_chave[chave], 2, str(valor))
        else:
            ws.append_row([chave, str(valor)], value_input_option="USER_ENTERED")
    limpar_cache("config")


def limpar_cache(*abas: str):
    """Limpa caches de leitura; sem argumentos limpa todos."""
    alvos = set(abas) or {"envios", "usuarios", "devolucoes", "itens", "cobrancas", "config", "chamados", "alertas", "emails"}
    funcoes = {
        "envios": ler_envios_colunas,
        "usuarios": ler_usuarios,
        "devolucoes": ler_devolucoes,
        "itens": ler_dev_itens,
        "cobrancas": ler_cobrancas,
        "config": get_config,
        "chamados": ler_chamados,
        "alertas": ler_alertas,
        "emails": ler_emails,
    }
    # As abas pequenas vêm do mesmo lote: limpar qualquer uma relê o lote.
    if alvos - {"envios", "chamados", "alertas", "emails"}:
        _ler_lote.clear()
    if not abas:
        # "Atualizar dados": também reabre as abas (caso tenham sido recriadas)
        # e relê a aba Auditoria G/P (bases que recebem só sacas).
        _WS_CACHE.clear()
        ler_bases_so_sacas.clear()
    for alvo in alvos:
        funcao = funcoes.get(alvo)
        if funcao is not None:
            funcao.clear()
        if alvo in _VERSOES:
            _VERSOES[alvo] += 1


# ---------------------------------------------------------------------------
# Escrita
# ---------------------------------------------------------------------------

def inserir_usuario(usuario, senha_hash, salt, destino, nome, perfil, ativo=True, email=""):
    ws = _aba(ABA_USUARIOS, CAB_USUARIOS)
    ws.append_row(
        [
            usuario,
            senha_hash,
            salt,
            destino,
            nome,
            perfil,
            "TRUE" if ativo else "FALSE",
            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            email,
            "TRUE",
            "",
            "",
        ],
        value_input_option="USER_ENTERED",
    )
    limpar_cache("usuarios")


def inserir_usuarios_lote(rows: list[list]):
    """Insere vários usuários de uma vez (cada `row` na ordem de CAB_USUARIOS)."""
    if not rows:
        return
    ws = _aba(ABA_USUARIOS, CAB_USUARIOS)
    ws.append_rows(rows, value_input_option="USER_ENTERED")
    limpar_cache("usuarios")


def definir_ativo(linha: int, ativo: bool):
    """Atualiza a coluna 'ativo' (7ª) de uma linha específica."""
    ws = _aba(ABA_USUARIOS, CAB_USUARIOS)
    ws.update_cell(linha, 7, "TRUE" if ativo else "FALSE")
    limpar_cache("usuarios")


def atualizar_senha_usuario(linha: int, senha_hash: str, salt: str):
    """Atualiza hash, salt e marca o primeiro acesso como concluído."""
    ws = _aba(ABA_USUARIOS, CAB_USUARIOS)
    ws.update_cell(linha, 2, senha_hash)
    ws.update_cell(linha, 3, salt)
    ws.update_cell(linha, 10, "FALSE")
    limpar_cache("usuarios")


def salvar_codigo_recuperacao(linha: int, codigo_hash: str, expira_em: str):
    """Salva o hash do código de recuperação e sua validade."""
    ws = _aba(ABA_USUARIOS, CAB_USUARIOS)
    ws.update_cell(linha, 11, codigo_hash)
    ws.update_cell(linha, 12, expira_em)
    limpar_cache("usuarios")


def limpar_codigo_recuperacao(linha: int):
    """Invalida o código de recuperação usado/expirado."""
    ws = _aba(ABA_USUARIOS, CAB_USUARIOS)
    ws.update_cell(linha, 11, "")
    ws.update_cell(linha, 12, "")
    limpar_cache("usuarios")
