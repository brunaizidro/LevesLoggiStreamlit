"""
Resumo automático para os GDL — "Leves sem devolução" do mês vigente.

Mesma conta da tela Acompanhamento de devoluções do portal:
  - bases que nunca devolveram ou estão há mais de 15 dias sem devolver;
  - só as que têm pendência no mês vigente (pendente e valor do mês);
  - envia para todos os usuários GDL ativos com e-mail e registra na aba Alertas.

Uso (na pasta do projeto):
  .venv\\Scripts\\python.exe scripts\\resumo_gdl.py                     -> envia para os GDL
  .venv\\Scripts\\python.exe scripts\\resumo_gdl.py --teste-para EMAIL  -> envia só para EMAIL (sem registrar)
  .venv\\Scripts\\python.exe scripts\\resumo_gdl.py --simular           -> só mostra o resumo, não envia

Credenciais: as mesmas do portal (arquivo .json da conta de serviço na pasta do
projeto ou .streamlit/secrets.toml); o e-mail sai pelo SMTP da aba Config.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import warnings

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)
os.chdir(RAIZ)
warnings.simplefilter("ignore")
logging.getLogger("streamlit").setLevel(logging.ERROR)

import pandas as pd  # noqa: E402

import data_extraction as dados  # noqa: E402
import data_processing as dp  # noqa: E402
import emailer  # noqa: E402

TIPOS = ["SACA", "GAYLORD", "PALLET"]


def _nomes_operacao() -> dict:
    nomes = {}
    for u in dados.ler_usuarios():
        if str(u.get("perfil", "")).lower() in ("admin", "gdl", "recebimento"):
            continue
        sig = dp._normalizar(u.get("destino", ""))
        if sig and sig != "*" and (sig not in nomes or u.get("ativo")):
            nomes[sig] = str(u.get("nome", "")).strip()
    return nomes


def montar_resumo(mes: str | None = None) -> tuple[str, str, list[dict]]:
    """(rótulo do mês, prazo dd/mm/aaaa, linhas) — mesma regra da tela Acompanhamento."""
    env = dp.envios_df()
    env = env[env["tipo"].isin(TIPOS)]
    mes = mes or env["mes"].max()
    hoje = dp.agora_sp().normalize()
    pr = dp.precos()

    bases = env.groupby("destino_norm").agg(sigla=("destino", "first"))
    devs = dp.devolucoes_df()
    if not devs.empty:
        devs = devs[devs["status"] != dp.STATUS_CANCELADO]
        bases = bases.join(devs.groupby("destino_norm").agg(n_dev=("id", "count"), ult_dev=("dt_criacao", "max")),
                           how="left")
    else:
        bases["n_dev"], bases["ult_dev"] = 0, pd.NaT
    bases["n_dev"] = bases["n_dev"].fillna(0).astype(int)
    bases["dias"] = (hoje - pd.to_datetime(bases["ult_dev"]).dt.normalize()).dt.days

    conc = dp.conciliacao(mes)
    conc = conc[conc["tipo"].isin(TIPOS)] if not conc.empty else conc
    pv = (conc.assign(dn=conc["destino"].map(dp._normalizar))
              .pivot_table(index="dn", columns="tipo", values="cobravel", aggfunc="sum", fill_value=0)
          if not conc.empty else pd.DataFrame())
    nomes = _nomes_operacao()

    linhas = []
    for dn, r in bases.iterrows():
        nunca = r["n_dev"] == 0
        if not nunca and r["dias"] <= 15:
            continue  # em dia
        q = {t: int(pv[t].get(dn, 0)) if t in pv.columns else 0 for t in TIPOS}
        total = sum(q.values())
        if total <= 0:
            continue
        linhas.append({
            "sigla": r["sigla"], "nome": nomes.get(dn, ""),
            "situacao": "Nunca devolveu" if nunca else ("Mais de 30 dias" if r["dias"] > 30 else "15 a 30 dias"),
            "sem_devolver": "nunca devolveu" if nunca else f"{int(r['dias'])} dias",
            **q, "total": total, "valor": sum(q[t] * float(pr.get(t, 0) or 0) for t in TIPOS),
        })
    linhas.sort(key=lambda x: -x["valor"])
    return dp.rotulo_mes(mes), f"{dp.prazo_devolucao(mes):%d/%m/%Y}", linhas


def main() -> int:
    ap = argparse.ArgumentParser(description="Resumo de Leves sem devolução para os GDL")
    ap.add_argument("--teste-para", help="envia só para este e-mail (sem cópia e sem registrar)")
    ap.add_argument("--simular", action="store_true", help="só mostra o resumo, não envia")
    args = ap.parse_args()

    rot, prazo, linhas = montar_resumo()
    valor = sum(x["valor"] for x in linhas)
    print(f"{rot} · prazo {prazo} · {len(linhas)} bases · {dp.fmt_brl(valor)}")
    if args.simular or not linhas:
        for x in linhas[:10]:
            print(f"  {x['sigla']:5} {x['sem_devolver']:>15}  {x['total']:>5} itens  {dp.fmt_brl(x['valor'])}")
        return 0

    if args.teste_para:
        original = emailer.enviar_email

        def so_teste(dest, assunto, corpo, **k):
            k.pop("destinatarios_adicionais", None)
            return original(args.teste_para, "[TESTE] " + assunto, corpo, copia_fixa=False, **k)

        emailer.enviar_email = so_teste
        ok, msg = emailer.enviar_resumo_gdl([args.teste_para], rot, prazo, linhas)
        print(("OK: " if ok else "FALHA: ") + msg)
        return 0 if ok else 1

    gdls = [str(u.get("email", "")).strip() for u in dados.ler_usuarios()
            if str(u.get("perfil", "")).lower() == "gdl" and u.get("ativo") and str(u.get("email", "")).strip()]
    ok, msg = emailer.enviar_resumo_gdl(gdls, rot, prazo, linhas)
    print(("OK: " if ok else "FALHA: ") + msg)
    if ok:
        dados.registrar_alerta({
            "data": dp.agora_sp().strftime("%Y-%m-%d %H:%M:%S"), "destino": "RESUMO GDL",
            "situacao": "automático (semanal)", "dias_sem_devolver": "",
            "pendente": sum(x["total"] for x in linhas), "email": ", ".join(gdls),
            "enviado_por": "agendamento"})
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
