"""
contato.py — formulário "Fale conosco / Dúvidas".

Reutilizável na tela de login (não autenticado) e dentro do app (pré-preenchido
com o e-mail do usuário logado). Envia para o e-mail de suporte definido pelo
admin em Configurações, com Reply-To do remetente.
"""

from __future__ import annotations

import time

import streamlit as st

import emailer

# Intervalo mínimo entre envios (por sessão) para evitar spam.
COOLDOWN_SEG = 60
# Anexos do chamado: só imagens, até 3 arquivos de até 5 MB cada.
TIPOS_IMAGEM = ["png", "jpg", "jpeg"]
MAX_ANEXOS = 3
MAX_MB = 5
SLA_TEXTO = "Respondemos em até 24 horas, somente em dias úteis."


def _normalizar(v) -> str:
    import unicodedata
    s = unicodedata.normalize("NFD", str(v or "").strip().lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def descobrir_base(nome: str, email: str) -> str:
    """Sigla da base de quem abriu o chamado sem estar logado.

    Procura no cadastro de usuários de operação: primeiro pelo e-mail, depois
    pelo nome da operação e, por fim, por uma sigla digitada no campo.
    """
    try:
        import data_extraction
        usuarios = [u for u in data_extraction.ler_usuarios()
                    if str(u.get("perfil", "")).lower() not in ("admin", "gdl", "recebimento")
                    and str(u.get("destino", "")).strip() not in ("", "*")]
    except Exception:  # noqa: BLE001 — sem planilha, o chamado segue sem base
        return ""
    email_n, nome_n = _normalizar(email), _normalizar(nome)
    for u in usuarios:
        emails = [_normalizar(e) for e in str(u.get("email", "")).replace(";", ",").split(",")]
        if email_n and email_n in emails:
            return str(u["destino"]).strip()
    for u in usuarios:
        if nome_n and nome_n == _normalizar(u.get("nome", "")):
            return str(u["destino"]).strip()
    siglas = {_normalizar(u["destino"]): str(u["destino"]).strip() for u in usuarios}
    for palavra in nome_n.replace("-", " ").replace("(", " ").replace(")", " ").split():
        if palavra in siglas:
            return siglas[palavra]
    return ""


def form_contato(key: str, nome: str = "", email: str = "", horizontal: bool = False,
                 contestacao: str = ""):
    """Renderiza o formulário de dúvidas. `key` deve ser único por local de uso.

    `horizontal=True`: duas colunas (dados e mensagem | anexo e envio), mais baixo —
    usado na janela de suporte da tela de login.
    `contestacao`: rótulo do mês (ex.: "Novembro/2026") quando a base veio pelo
    botão "Contestar valores" do e-mail de pendência; o chamado é gravado como
    contestação daquele mês e vai também para os GDL.
    """
    if not emailer.email_suporte() or not emailer.smtp_configurado():
        st.caption("Canal de dúvidas indisponível no momento.")
        return

    ts_key = f"_duvida_ts_{key}"

    with st.form(f"contato_{key}", clear_on_submit=True, border=not horizontal):
        if horizontal:
            esq, dir_ = st.columns([1.25, 1], gap="medium")
        else:
            esq = dir_ = st.container()
        u = st.session_state.get("usuario") or {}
        base_logado = str(u.get("destino", "") or "").strip()
        base_logado = "" if base_logado in ("", "*") else base_logado
        with esq:
            c1, c2 = st.columns(2)
            if base_logado:
                # Logado: a operação vem do cadastro (com a sigla) e não é editável.
                c1.text_input("Sua operação", value=f"{nome or u.get('nome', '')} · {base_logado}",
                              key=f"ct_nome_{key}", disabled=True)
                nome_in = nome or str(u.get("nome", ""))
            else:
                nome_in = c1.text_input("Sua operação", value=nome, key=f"ct_nome_{key}",
                                        placeholder="Ex.: Leve - PR Cascavel 2 ou a sigla da base")
            email_in = c2.text_input("Seu e-mail", value=email, key=f"ct_mail_{key}",
                                     placeholder="para retornarmos")
            if contestacao:
                msg_in = st.text_area(f"O que não confere em {contestacao}?", key=f"ct_msg_{key}", height=140,
                                      placeholder="Ex.: recebemos 40 sacas e não 60; já devolvemos 10 gaylords em "
                                                  "28/11 (romaneio DEV-...).")
            else:
                msg_in = st.text_area("Sua dúvida", key=f"ct_msg_{key}",
                                      placeholder="Descreva sua dúvida...", height=120 if horizontal else None)
        with dir_:
            arquivos = st.file_uploader(
                "Anexar imagens (opcional)", type=TIPOS_IMAGEM, accept_multiple_files=True,
                key=f"ct_anexo_{key}", help=f"Prints da tela ajudam a resolver mais rápido. Até {MAX_ANEXOS} imagens de {MAX_MB} MB.")
            if not horizontal:
                st.caption(f"⏱ {SLA_TEXTO}")
            enviar = st.form_submit_button("Enviar contestação" if contestacao else "Enviar dúvida",
                                           type="primary", width="stretch")

    if enviar:
        restante = COOLDOWN_SEG - (time.time() - st.session_state.get(ts_key, 0))
        if restante > 0:
            st.warning(f"Aguarde {int(restante)}s antes de enviar outra mensagem.")
            return
        arquivos = list(arquivos or [])
        if len(arquivos) > MAX_ANEXOS:
            st.error(f"Envie no máximo {MAX_ANEXOS} imagens.")
            return
        grandes = [a.name for a in arquivos if a.size > MAX_MB * 1024 * 1024]
        if grandes:
            st.error(f"Imagem acima de {MAX_MB} MB: " + ", ".join(grandes))
            return
        anexos = [(a.name, a.getvalue(), a.type or "image/png") for a in arquivos]
        base = base_logado or descobrir_base(nome_in, email_in)
        origem = "tela de login" if not u else {"admin": "Portal (administrador)", "gdl": "Portal (GDL)",
                                                 "recebimento": "Portal (recebimento)"}.get(
                                                     str(u.get("perfil", "")).lower(), "Portal (base)")
        copias = None
        if contestacao:
            origem = f"Contestação · {contestacao}"
            # Os GDL acompanham as contestações e entram em contato com a base.
            import data_extraction
            copias = [str(x.get("email", "")).strip() for x in data_extraction.ler_usuarios()
                      if str(x.get("perfil", "")).lower() == "gdl" and x.get("ativo") and str(x.get("email", "")).strip()]
        ok, resp = emailer.enviar_duvida(nome_in, email_in, msg_in, anexos=anexos or None,
                                         base=base, origem=origem, copias=copias)
        if ok:
            st.session_state[ts_key] = time.time()
            if contestacao:
                st.session_state.pop("_contestar", None)
                st.success(f"Contestação {resp} registrada. O time de Materiais e os GDL vão analisar e "
                           f"retornar por e-mail. {SLA_TEXTO}")
            else:
                st.success(f"Chamado {resp} aberto. {SLA_TEXTO} Retornaremos por e-mail.")
        else:
            st.error(resp)
