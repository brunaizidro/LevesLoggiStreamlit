"""
portal_admin.py — Portal do administrador (Gestão de Materiais), visual novo.

Layout no padrão do protótipo aprovado: menu lateral branco com seções
(OPERAÇÃO / GESTÃO / SUPORTE), barra superior com trilha, busca, aviso e
usuário; conteúdo em cartões claros com azul Loggi.

Telas novas (só leitura, leves): Início, Retornos e romaneios, Indicadores e
Bases. As telas que GRAVAM dados (receber devolução, devolução manual,
conciliação/fechamento, cobranças, usuários, configurações) reaproveitam as
páginas existentes, para não mexer em regra de negócio.
"""

from __future__ import annotations

import base64
import functools
import html
import os
import re

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import contato
import data_extraction as dados
import data_processing as dp
import emailer
import manual
import romaneio

CHAVE = "adm_pagina"
CHAVE_SUB = "adm_sub"
CHAVE_BUSCA = "adm_busca"

MENU = [
    ("Operação", [
        ("Envios", ":material/local_shipping:"),
        ("Devoluções", ":material/assignment_return:"),
        ("Recebimentos", ":material/inbox:"),
    ]),
    ("Gestão", [
        ("Pendências", ":material/pending_actions:"),
        ("Acompanhamento", ":material/monitoring:"),
        ("Cobranças", ":material/receipt_long:"),
        ("Chamados", ":material/support_agent:"),
        ("Bases e usuários", ":material/store:"),
        ("Configurações", ":material/settings:"),
    ]),
    ("Suporte", [
        ("Manual e ajuda", ":material/help:"),
    ]),
]
PAGINAS = [p for _, itens in MENU for p, _ in itens]

# O mesmo portal atende Admin, GDL e Leve (operação); muda o que cada um vê.
#  - GDL: todas as bases, sem Recebimentos/Configurações; não registra devolução
#    nem fecha cobrança; cadastra apenas usuários de operação.
#  - Leve: só a própria base (filtro de operação fixo) e registra as devoluções dela.
PAGINAS_PERFIL = {
    "gdl": {"Envios", "Devoluções", "Pendências", "Acompanhamento", "Cobranças", "Bases e usuários", "Manual e ajuda"},
    "operacao": {"Envios", "Devoluções", "Cobranças", "Manual e ajuda"},
    # Almox (perfil Recebimento): só confere devoluções no CD, com a mesma tela do admin.
    "recebimento": {"Recebimentos", "Manual e ajuda"},
}
PAPEL_PERFIL = {"admin": "Gestão de Materiais", "gdl": "GDL", "recebimento": "Recebimento"}


def _usuario() -> dict:
    return st.session_state.get("usuario") or {}


def _perfil() -> str:
    p = str(_usuario().get("perfil", "")).strip().lower()
    return p if p in ("admin", "gdl", "recebimento") else "operacao"


def _eh_admin() -> bool:
    return _perfil() == "admin"


def _minha_base() -> str | None:
    """Sigla da base do usuário Leve; None para Admin e GDL (veem todas)."""
    if _perfil() != "operacao":
        return None
    return str(_usuario().get("destino", "")).strip()


def _da_minha_base(df: pd.DataFrame, col: str = "destino") -> pd.DataFrame:
    """Para a Leve, mantém só as linhas da própria base; Admin/GDL: tudo."""
    base = _minha_base()
    if base is None or df.empty:
        return df
    alvo = dp._normalizar(base)
    if not alvo or alvo == "*":  # Leve sem sigla cadastrada: não mostra nada
        return df.iloc[0:0]
    return df[df[col].map(dp._normalizar) == alvo]


def _menu() -> list:
    permitidas = PAGINAS_PERFIL.get(_perfil())
    if permitidas is None:
        return MENU
    menu = [(sec, [(n, i) for n, i in itens if n in permitidas]) for sec, itens in MENU]
    return [(sec, itens) for sec, itens in menu if itens]

TIPOS = ["SACA", "GAYLORD", "PALLET"]


def _valor_it(qtd, tipo, precos: dict) -> float:
    """Quantidade × preço do insumo (0 quando o preço não está cadastrado)."""
    return float(qtd or 0) * float(precos.get(str(tipo).upper(), 0) or 0)


NOME = {"SACA": "Sacas", "GAYLORD": "Gaylords", "PALLET": "Pallets"}

# Bases da aba "Auditoria G/P" (recebem só sacas): selo e card dos insumos que não se aplicam.
_ROT_SO_SACAS = dp.rotulo_mes(dp.SO_SACAS_DESDE)
_SELO_SO_SACAS_HTML = (
    "<div class='pd-faixa azul'><b>Esta base recebe só sacas.</b> A partir de "
    f"{_ROT_SO_SACAS}, gaylords e pallets não entram mais no saldo nem na cobrança.</div>")
_CHIP_SO_SACAS = "<span class='chip-so-sacas' title='Base recebe só sacas (aba Auditoria G/P)'>Só sacas</span>"


def _card_nao_se_aplica(t: str) -> None:
    _md(f"<div class='dv-nome'>{NOME[t].upper()}</div><div class='dv-saldo zero'>—</div>"
        "<div class='dv-sub'>não se aplica · base recebe só sacas</div>")
COR = {"SACA": "#006aff", "GAYLORD": "#00baff", "PALLET": "#9cc3ff"}
STATUS = {
    "EM_TRANSITO": ("Em trânsito", "azul"),
    "RECEBIDO": ("Recebido", "verde"),
    "CONFERIDO": ("Conferido", "verde"),
    "DIVERGENTE": ("Divergente", "amarelo"),
    "CANCELADO": ("Cancelado", "cinza"),
}

_CSS = """
<link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
:root{--azul:#006aff;--azul-claro:#00baff;--azul-bg:#eaf3ff;--texto:#14213d;--texto-2:#66728a;--linha:#e6ebf3;
  --fundo:#f5f8fc;--verde:#0f7b5f;--verde-bg:#e3f6ee;--amarelo:#8a5a00;--amarelo-bg:#fdf0d5;--vermelho:#b42318;--vermelho-bg:#fdecea}
[data-testid="stApp"] *:not([data-testid="stIconMaterial"]):not(.material-symbols-rounded){font-family:Montserrat,sans-serif!important}
/* Esconde o aviso "Press Enter to submit form / to apply" dos campos */
[data-testid="InputInstructions"]{display:none!important}
/* Devoluções: rótulo da foto do veículo no mesmo negrito dos outros campos (ex.: Placa do veículo) */
[data-testid="stFileUploader"] [data-testid="stWidgetLabel"] p,
[data-testid="stFileUploader"] [data-testid="stWidgetLabel"] strong{font-weight:700!important;
  font-size:13.5px!important;color:#14213d!important}
/* Devoluções: pergunta do mês em destaque (admin e Leve) */
/* mais específico que a regra geral [class*="st-key-ad-box-"] (que dá padding às caixas) */
div[class*="st-key-ad-box-"].st-key-ad-box-dev-mes{background:transparent!important;border:0!important;
  box-shadow:none!important;padding:0!important;margin:0!important;border-radius:0!important;gap:8px!important}
.dev-mes-tit{font-size:14px;font-weight:700;color:#14213d;margin:6px 0 0;line-height:1.3}
.st-key-ad-box-dev-mes [data-testid="stHorizontalBlock"]{margin-top:24px!important}
.st-key-ad-box-dev-mes [data-testid="stColumn"]:has(button){min-width:200px!important}
.dev-mes-dica{display:flex;align-items:center;gap:6px;font-size:13px;font-weight:600;color:#8a5a00;margin-top:4px}
.dev-mes-dica .material-symbols-rounded{font-size:18px}
/* cartões de mês */
.st-key-ad-box-dev-mes [data-testid="stButton"] button{min-height:50px!important;border-radius:10px!important;
  justify-content:flex-start!important;text-align:left!important;padding:6px 14px!important;
  border:1.5px solid #d6e4fb!important;background:#ffffff!important;color:#14213d!important;
  box-shadow:0 2px 6px rgba(20,33,61,.05)!important;transition:all .15s ease}
.st-key-ad-box-dev-mes [data-testid="stButton"] button:hover{border-color:#006aff!important;background:#f3f8ff!important}
.st-key-ad-box-dev-mes [data-testid="stButton"] button > div,
.st-key-ad-box-dev-mes [data-testid="stButton"] button [data-testid="stMarkdownContainer"]{width:100%!important;
  text-align:left!important;justify-content:flex-start!important}
.st-key-ad-box-dev-mes [data-testid="stButton"] button p span{color:#c2410c!important;font-weight:700!important}
.st-key-ad-box-dev-mes [data-testid="stButton"] button[kind="primary"] p span{color:#ffe4b5!important}
.st-key-ad-box-dev-mes [data-testid="stButton"] button p{margin:0!important;font-size:11px!important;
  font-weight:600!important;color:#66728a!important;line-height:1.35!important;text-align:left!important}
.st-key-ad-box-dev-mes [data-testid="stButton"] button p strong{display:inline-block;font-size:14px!important;
  font-weight:700!important;color:#14213d!important;margin-bottom:1px}
.st-key-ad-box-dev-mes [data-testid="stButton"] button[kind="primary"]{background:#006aff!important;
  border-color:#006aff!important;box-shadow:0 3px 10px rgba(0,106,255,.2)!important}
.st-key-ad-box-dev-mes [data-testid="stButton"] button[kind="primary"] p,
.st-key-ad-box-dev-mes [data-testid="stButton"] button[kind="primary"] p strong{color:#ffffff!important}
[data-testid="stApp"] [data-testid="stIconMaterial"]{font-family:"Material Symbols Rounded"!important;font-weight:400!important}
[data-testid="stApp"],[data-testid="stMain"],[data-testid="stAppViewContainer"]{background:#ffffff!important;color:var(--texto)}
[data-testid="stHeader"],[data-testid="stToolbar"],[data-testid="stSidebarCollapsedControl"],[data-testid="collapsedControl"],
[data-testid="stSidebarCollapseButton"],[data-testid="stSidebarHeader"]{display:none!important}
[data-testid="stMainBlockContainer"]{max-width:100%!important;padding:22px 24px 60px 28px!important}
[data-testid="stApp"] input,[data-testid="stApp"] textarea,[data-testid="stApp"] button,[data-testid="stApp"] [data-baseweb="select"] *{font-family:Montserrat,sans-serif!important}
.ad-big{background:#fff;border:1px solid var(--linha);border-top:6px solid var(--azul);border-radius:20px;padding:22px 26px 20px;min-height:168px;box-sizing:border-box;display:flex;flex-direction:column}
.ad-big .v{font-size:46px;font-weight:800;color:#14213d;line-height:1;letter-spacing:-1px}
.ad-big .l{font-size:16px;font-weight:700;color:#14213d;margin-top:14px}
.ad-big .s{font-size:12.5px;font-weight:600;color:#6b7a90;margin-top:6px}
/* Envios: mesmas medidas dos cartões de Devoluções */
.ad-big.env{padding:16px 20px 14px;min-height:0;border-radius:18px;border-top-width:5px}
.ad-big.env .v{font-size:32px;line-height:1.1;letter-spacing:-.5px}
.ad-big.env .l{font-size:13px;font-weight:800;letter-spacing:.06em;margin-top:6px}
.ad-big.env .s{font-size:12px;margin-top:4px}
.ad-grade{max-height:640px;overflow:auto;border-radius:12px}
.ad-t2{width:100%;border-collapse:separate;border-spacing:0;font-size:14px}
.ad-t2 thead th{position:sticky;top:0;z-index:1;background:#f4f6fa;color:#5f6b7d;font-size:12px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:16px 14px;text-align:center}
.ad-t2 thead th:first-child{text-align:left;border-radius:10px 0 0 0}.ad-t2 thead th:last-child{border-radius:0 10px 0 0}
.ad-t2 td{padding:14px;border-bottom:1px solid #edf0f5;text-align:center;color:#1f2a3d;font-variant-numeric:tabular-nums}
.ad-t2 td:first-child{text-align:left;font-weight:700;color:#14213d}
.ad-t2 td.b{font-weight:700}
.ad-t2,.ad-t2 th,.ad-t2 td,.ad-t2 tr{border-left:0!important;border-right:0!important;border-top:0!important;box-shadow:none!important}
.ad-t2 td{border-bottom:1px solid #edf0f5!important}.ad-t2 th{border-bottom:0!important}
.ad-t2 tr.tot td{border-top:2px solid #d9e2f0!important;border-bottom:0!important}
.ad-grade table{margin:0!important}
.ad-t2 tr.tot td{border-top:2px solid #d9e2f0;border-bottom:0;font-weight:800;background:#fafcff}
.st-key-ad-box-env-filtros label, .st-key-ad-box-env-filtros label *,.st-key-ad-box-env-filtros [data-baseweb='select'] *,.st-key-ad-box-env-filtros input{font-weight:700!important}
.st-key-ad-box-env-filtros [data-baseweb='select'] [aria-hidden] {font-weight:700!important}
.st-key-ad-env-limpar button{background:#e6f0ff!important;color:#0050c8!important;border:0!important;border-radius:999px!important;min-height:40px!important;font-weight:700!important;box-shadow:none!important}
.st-key-ad-env-limpar button p{white-space:nowrap!important;overflow:visible!important;text-overflow:clip!important}
.st-key-ad-env-limpar button *{color:#0050c8!important;-webkit-text-fill-color:#0050c8!important;font-weight:700!important;font-size:13px!important}
.st-key-ad-env-limpar button [data-testid='stIconMaterial']{font-size:17px!important}
.st-key-ad-env-limpar button:hover{background:#d6e7ff!important}
.ad-big.ad-big-destaque{background:#eef5ff;border-color:#d7e6ff;border-top-color:var(--azul)}
.ad-big.ad-big-destaque .v{color:#0050c8}
.ch-pills{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:4px 0 6px}
.ch-pill{background:#f1f5fb;border-radius:999px;padding:8px 16px;font-size:13.5px;font-weight:600;color:#4a5a75}
.ch-pill b{font-weight:800;color:#14213d;font-size:15px;margin-left:4px}.ch-pill.az{background:#eaf3ff;color:#0050c8}.ch-pill.az b{color:#0050c8}
.ch-pill .up{color:#b42318;font-weight:700;margin-left:6px}.ch-pill .down{color:#0f7b5f;font-weight:700;margin-left:6px}
.ch-spark{display:flex;align-items:flex-end;gap:3px;height:42px;margin-top:10px}.ch-spark span{flex:1;border-radius:3px;background:#006aff;min-height:2px}
.ch-spark span.z{background:#e3e9f2}.ch-spark span.fds{background:#c9d6ea}
.ch-spark-l{display:flex;justify-content:space-between;font-size:11px;color:#97a2b4;font-weight:600;margin-top:4px}
.ch-t{width:100%;border-collapse:collapse;font-size:13.5px;table-layout:fixed}
.ch-t th{font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em;text-align:left;padding:10px 12px;border-bottom:1px solid #e3e9f2}
.ch-t td{padding:12px;border-bottom:1px solid #eef2f7;color:#14213d;vertical-align:top}
.ch-t tr:hover td{background:#f7f9fc}
.ch-t td.n{font-weight:800;white-space:nowrap}.ch-t td.d{color:#66728a;white-space:nowrap}
.ch-t td.m{color:#4a5a75;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.ch-t td.o{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-weight:600}
.ch-cards{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px;margin:6px 0 4px}
.ch-card{background:#fff;border:1px solid var(--linha);border-radius:14px;padding:14px 16px}
.ch-card .l{font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em}
.ch-card .v{font-size:26px;font-weight:800;color:#14213d;line-height:1.15;margin-top:6px;letter-spacing:-.5px}
.ch-card .v small{font-size:13px;font-weight:700;color:#66728a;margin-left:3px}
.ch-card .s{font-size:12px;font-weight:600;color:#8a96aa;margin-top:2px}
.ch-card.az .v{color:#0050c8}.ch-card.am .v{color:#b54708}.ch-card.vd .v{color:#0f7b5f}
.ch-sel{display:inline-block;border-radius:999px;padding:3px 10px;font-size:12px;font-weight:700;white-space:nowrap}
.ch-t th{white-space:nowrap}
.ch-t.ac-t th{white-space:normal;word-break:normal;overflow-wrap:normal;line-height:1.3;vertical-align:bottom;font-size:10.5px;letter-spacing:.03em;padding:10px 6px}
.ch-t.ac-t td{padding:12px 6px}
.ch-sel.sim{background:#e5f6ec;color:#0f7b5f}.ch-sel.nao{background:#fff4d6;color:#9a6700}.ch-sel.anx{background:#eaf3ff;color:#0050c8}.ch-sel.nova{background:#fdecec;color:#b42318}
.ch-t td.c{text-align:center}.ch-t th.c{text-align:center}
@media (max-width:1100px){.ch-cards{grid-template-columns:repeat(2,minmax(0,1fr))}}
.ad-big .d{font-size:12.5px;font-weight:700;margin-top:8px}.ad-big .d.up{color:#0f7b5f}.ad-big .d.down{color:#b42318}.ad-big .d.neu{color:#6b7a90}
.env-saldo{display:flex;align-items:center;gap:14px;background:#fff8e6;border:1px solid #f6dfa4;border-radius:16px;padding:14px 20px;color:#7a5200;font-size:14px}
.env-saldo b{font-weight:800}.env-saldo .ic{width:38px;height:38px;flex:0 0 38px;border-radius:12px;background:#ffefc2;display:flex;align-items:center;justify-content:center}
.st-key-ad-box-env-tab [data-testid="stExpander"]{border:1px solid var(--linha)!important;border-radius:16px!important;background:#fff!important}
.st-key-ad-box-env-tab [data-testid="stExpander"] summary p{font-weight:700!important;color:#14213d!important}
.rc-id{display:flex;align-items:center;gap:12px;font-size:22px;font-weight:800;color:#14213d;margin:0 0 14px}
.rc-meta{display:grid;grid-template-columns:2.2fr 1fr 1fr 1.4fr 1.2fr;background:#f4f6fa;border-radius:12px;padding:14px 18px;gap:12px}
.rc-l{font-size:12px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#5f6b7d}
.rc-v{font-size:14.5px;font-weight:700;color:#14213d;margin-top:4px}
[class*='st-key-ad-rec-aceitar-'] button{background:#e6f0ff!important;color:#0050c8!important;border:0!important;border-radius:999px!important;min-height:42px!important;font-weight:700!important;box-shadow:none!important}
[class*='st-key-ad-rec-aceitar-'] button *{color:#0050c8!important;-webkit-text-fill-color:#0050c8!important;font-weight:700!important}
[class*='st-key-ad-rec-aceitar-'] button:hover{background:#d6e7ff!important}
.st-key-ad-box-rec-filtros label,.st-key-ad-box-rec-filtros label *,.st-key-ad-box-rec-filtros [data-baseweb='select'] *,.st-key-ad-box-rec-contar label,.st-key-ad-box-rec-contar label *{font-weight:700!important}
.st-key-ad-box-rec-contar input{font-size:15px!important;font-weight:700!important}
.st-key-ad-box-rec-contar [data-testid='stNumberInput']{max-width:220px}
.st-key-ad-box-rec-contar [data-testid='stNumberInput'] [data-baseweb='input']{min-height:34px!important;height:34px!important}
.st-key-ad-box-rec-contar [data-testid='stFormSubmitButton'] button{min-height:36px!important;height:36px!important;border-radius:999px!important;padding:0 18px!important;font-size:13px!important}
.st-key-ad-box-rec-contar [data-testid='stFormSubmitButton'] button *{font-size:13px!important}
.st-key-ad-box-rec-contar label p{font-size:13px!important}
[data-testid='stMain'] [data-testid='stSegmentedControl'] button{font-weight:700!important}
.ad-big .v.pd-v{font-size:clamp(24px,2.3vw,36px);white-space:nowrap}
.st-key-ad-box-pd-filtros + div .ad-big .l{white-space:nowrap}
.ad-big.pd-card{border-top-color:#f2a7a7}
.ad-big.pd-card.pd-card-destaque{background:#fff1f1;border-color:#f8d6d6;border-top-color:#f2a7a7}
.ad-big.pd-card.pd-card-destaque .v{color:#b42318}
.ad-pill.vermelho{background:#fdecea;color:#b42318}
.rk-lista{display:flex;flex-direction:column;gap:4px}
.rk{display:flex;align-items:center;gap:12px;padding:8px 4px;border-bottom:1px solid #edf0f5}.rk:last-child{border-bottom:0}
.rk-n{width:28px;height:28px;flex:0 0 28px;border-radius:50%;background:#eef2f7;color:#5f6b7d;font-size:12.5px;font-weight:800;display:flex;align-items:center;justify-content:center}
.rk:nth-child(-n+3) .rk-n{background:#fdecea;color:#b42318}
.rk-c{flex:1;min-width:0}
.rk-l{display:flex;align-items:baseline;gap:10px}
.rk-l b{font-size:14px;font-weight:800;color:#14213d;min-width:44px}
.rk-l span{font-size:12px;font-weight:600;color:#6b7a90;flex:1}
.rk-l em{font-style:normal;font-size:14px;font-weight:800;color:#14213d;white-space:nowrap}
.rk-b{height:6px;background:#f1f4f8;border-radius:999px;margin-top:6px;overflow:hidden}
.rk-b span{display:block;height:100%;border-radius:999px;background:linear-gradient(90deg,#00baff 25%,#006aff 75%)}
[class*='st-key-ad-dev-card-']{background:#fff;border:1px solid var(--linha);border-top:6px solid #f2a7a7;border-radius:20px;padding:18px 20px 14px!important;min-height:210px}
.st-key-ad-dev-card-total{min-height:0!important}
[data-testid='stHorizontalBlock']:has(.st-key-ad-dev-card-total){align-items:stretch!important}
[data-testid='stHorizontalBlock']:has(.st-key-ad-dev-card-total)>[data-testid='stColumn']>[data-testid='stVerticalBlock']{height:100%}
[data-testid='stHorizontalBlock']:has(.st-key-ad-dev-card-total)>[data-testid='stColumn']>[data-testid='stVerticalBlock']>[data-testid='stLayoutWrapper']{flex:1 1 auto;display:flex;flex-direction:column}
[data-testid='stHorizontalBlock']:has(.st-key-ad-dev-card-total) [class*='st-key-ad-dev-card-']{flex:1 1 auto;height:100%}
[class*='st-key-ad-dev-form-'] [data-testid='stHorizontalBlock']:first-of-type{align-items:stretch!important}
[class*='st-key-ad-dev-form-'] [data-testid='stColumn'] > [data-testid='stVerticalBlock']{height:100%}
.st-key-ad-dev-card-total{height:100%}
.dv-nome{font-size:13px;font-weight:800;letter-spacing:.06em;color:#14213d}
.dv-saldo{font-size:32px;font-weight:800;color:#b42318;line-height:1.1;margin-top:6px;letter-spacing:-.5px}
.dv-saldo.zero{color:#0f7b5f}.dv-saldo.valor{font-size:clamp(24px,2.2vw,34px);white-space:nowrap}
.dv-sub{font-size:12px;font-weight:600;color:#6b7a90;margin:4px 0 10px}
.st-key-ad-dev-conf-foto{background:#eaf3ff;border:1px solid #b9d6ff;border-radius:14px;padding:16px 18px;margin-top:8px}
.dv-conf-tit{font-size:15px;font-weight:700;color:#14213d;margin-bottom:10px}
[class*="st-key-ad-dev-foto-sim-"] button p{font-weight:700}
.dv-ok{display:inline-block;background:#e3f6ee;color:#0f7b5f;border-radius:999px;padding:5px 12px;font-size:12px;font-weight:700}
[class*='st-key-ad-dev-card-'] input{font-size:20px!important;font-weight:800!important;text-align:center}
[class*='st-key-ad-dev-card-'] label p{font-weight:700!important;font-size:13px!important}
[class*='st-key-ad-dev-form-'] [data-testid='stFormSubmitButton'] button{min-height:52px!important;font-size:15px!important;padding:0 28px!important;border-radius:14px!important}
.st-key-ad-box-dev-filtros label,.st-key-ad-box-dev-filtros label *,.st-key-ad-box-dev-filtros [data-baseweb='select'] *{font-weight:700!important}
.st-key-ad-dev-cab{background:#f4f6fa;border-radius:10px;padding:0!important;min-height:44px;display:flex;align-items:center}
.st-key-ad-dev-cab > div{width:100%}
[class*='st-key-ad-dev-linha-'] [data-testid='stMarkdownContainer'],.st-key-ad-dev-cab [data-testid='stMarkdownContainer']{margin-bottom:0!important}
[class*='st-key-ad-dev-linha-'] [data-testid='stHorizontalBlock'],.st-key-ad-dev-cab [data-testid='stHorizontalBlock']{align-items:center!important}
[class*='st-key-ad-dev-linha-'] [data-testid='stColumn'],.st-key-ad-dev-cab [data-testid='stColumn']{display:flex;flex-direction:column;justify-content:center;align-items:center}
[class*='st-key-ad-dev-linha-']{min-height:64px;display:flex;align-items:center}
[class*='st-key-ad-dev-linha-'] > div{width:100%}
[class*='st-key-ad-dev-rom-'] [data-testid='stDownloadButton']{display:flex;justify-content:center;width:100%}
html body [data-testid='stMain'] [data-testid='stForm'] [data-testid='stTextInput'] label,html body [data-testid='stMain'] [data-testid='stForm'] [data-testid='stTextInput'] label *{font-weight:700!important;font-size:13.5px!important;color:#14213d!important}
[class*='st-key-ad-dev-form-'] [data-testid='stFormSubmitButton'] button *,html body [data-testid='stMain'] [data-testid='stForm'] [data-testid='stFormSubmitButton'] button p{font-weight:800!important}
.dv-sucesso{background:#e3f6ee;border:1px solid #bfe8d6;border-radius:14px;padding:14px 18px;color:#0b5e48}
.dv-sucesso b{display:block;font-size:16px;font-weight:800;color:#0f7b5f}
.dv-sucesso span{font-size:13.5px;font-weight:600}.dv-sucesso strong{font-weight:800;color:#0b5e48}
.st-key-ad-dev-ok{margin:6px 0 10px}
[class*='st-key-ad-dev-okrom-'] button{background:#0f7b5f!important;color:#fff!important;border:0!important;border-radius:999px!important;font-weight:700!important}
[class*='st-key-ad-dev-okrom-'] button *{color:#fff!important;-webkit-text-fill-color:#fff!important;font-weight:700!important}
.dv-vazio{background:#fdf0d5;border-radius:12px;padding:16px 18px;color:#7a4f00}
.dv-vazio b{display:block;font-size:15px;font-weight:800}.dv-vazio span{font-size:13px;font-weight:600}
.ad-tit .ad-mes{font-size:13px;padding:4px 12px;margin-left:4px}
.pd-faixa .ad-mes{padding:2px 10px;font-size:12.5px;background:#dde3ec;color:#33415c}
.dv-th{color:#5f6b7d;font-size:12px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;padding:0 6px;line-height:44px;text-align:center;width:100%}
.dv-td .ad-pill{display:inline-block;width:auto;max-width:fit-content}
[class*='st-key-ad-dev-linha-']{border-bottom:1px solid #edf0f5;padding:6px 0!important}
.dv-td{width:100%;text-align:center;font-size:14px;color:#1f2a3d}.dv-td b{font-weight:700}.dv-td span{display:block;font-size:12px;color:#6b7a90;font-weight:600}
[class*='st-key-ad-dev-rom-']{display:flex;justify-content:center}
[class*='st-key-ad-dev-rom-'] button{background:#e6f0ff!important;color:#0050c8!important;border:0!important;border-radius:999px!important;min-height:32px!important;height:32px!important;padding:0 14px!important;font-weight:700!important;box-shadow:none!important}
[class*='st-key-ad-dev-rom-'] button *{color:#0050c8!important;-webkit-text-fill-color:#0050c8!important;font-weight:700!important;font-size:12.5px!important}
[class*='st-key-ad-dev-rom-'] button:hover{background:#d6e7ff!important}
.st-key-ad-box-cb-filtros label,.st-key-ad-box-cb-filtros label *,.st-key-ad-box-cb-filtros [data-baseweb='select'] *{font-weight:700!important}
.st-key-ad-cb-limpar button,.st-key-ad-cb-xlsx button{background:#e6f0ff!important;color:#0050c8!important;border:0!important;border-radius:999px!important;min-height:36px!important;font-weight:700!important;box-shadow:none!important}
.st-key-ad-cb-limpar button *,.st-key-ad-cb-xlsx button *{color:#0050c8!important;-webkit-text-fill-color:#0050c8!important;font-weight:700!important;font-size:13px!important}
.st-key-ad-cb-limpar button p{white-space:nowrap!important}
.st-key-ad-cb-xlsx{margin-top:12px}.st-key-ad-cb-xlsx button{width:auto!important;min-height:32px!important;height:32px!important;padding:0 16px!important}
.cb-t td:first-child{text-align:center}.cb-t thead th:first-child{text-align:center}
.st-key-ad-us-busca label p,.st-key-ad-bases-busca label p{font-size:14px!important;font-weight:700!important}
.us-t{table-layout:fixed}.us-t td{font-size:13.5px;word-break:break-word}
.us-t th:nth-child(1),.us-t td:nth-child(1){width:30%;text-align:left}
.us-t th:nth-child(2),.us-t td:nth-child(2){width:10%}.us-t th:nth-child(3),.us-t td:nth-child(3){width:9%}
.us-t th:nth-child(4),.us-t td:nth-child(4){width:27%;font-size:12.5px;color:#5f6b7d}
.us-t th:nth-child(5),.us-t td:nth-child(5){width:12%}.us-t th:nth-child(6),.us-t td:nth-child(6){width:12%}
.st-key-ad-box-us-novo label p{font-weight:700!important;font-size:13px!important}
.st-key-ad-us-novo{padding-bottom:8px}.st-key-ad-us-novo p{font-weight:700!important}
.bs-t td:first-child,.bs-t thead th:first-child{text-align:center}
.bs-t td.bs-nome{font-weight:600}
[class*='st-key-ad-box-cfg-'] label p{font-weight:700!important;font-size:13px!important;color:#14213d!important}
[class*='st-key-ad-box-cfg-'] textarea{font-size:13.5px!important;line-height:1.6!important}
.ad-tit > div .ad-pill{margin-left:8px;vertical-align:middle}
.st-key-ad-box-aj{border-top:6px solid var(--azul)!important;border-radius:20px!important;padding:22px 24px!important}
.aj-cab{display:flex;align-items:center;gap:14px;margin-bottom:8px}
.aj-ic{width:48px;height:48px;border-radius:14px;background:var(--azul-bg);color:var(--azul);display:flex;align-items:center;justify-content:center;flex:0 0 48px}
.aj-ic span,.aj-ic .material-symbols-rounded{font-size:28px!important}
[class*='st-key-ct_anexo_'] [data-testid='stFileUploaderDropzoneInstructions'] span{display:none!important}
[class*='st-key-ct_anexo_'] [data-testid='stFileUploaderDropzoneInstructions']::after{content:'PNG ou JPG · até 3 imagens de 5 MB';font-size:12.5px;color:#6b7a90;font-weight:600}
.aj-cab b{display:block;font-size:20px;font-weight:800;color:#14213d}.aj-cab > div > span{font-size:13px;font-weight:600;color:#5f6b7d}
.aj-sla{margin-left:auto;background:#e3f6ee;color:#0f7b5f;font-weight:800;font-size:13px;border-radius:999px;padding:8px 14px;white-space:nowrap}
.aj-passo{display:flex;gap:12px;padding:12px 0;border-bottom:1px solid #edf0f5;font-size:13px;color:#5f6b7d;font-weight:600}.aj-passo:last-child{border-bottom:0}
.aj-passo > span{width:26px;height:26px;flex:0 0 26px;border-radius:50%;background:var(--azul-bg);color:var(--azul);font-weight:800;display:flex;align-items:center;justify-content:center}
.aj-passo b{display:block;color:#14213d;font-size:14px;font-weight:800;margin-bottom:2px}.aj-passo b.az{display:inline;color:var(--azul)}
.st-key-ad-box-aj label p{font-weight:700!important;font-size:13px!important}
.st-key-ad-manual button{background:#e6f0ff!important;color:#0050c8!important;border:0!important;border-radius:999px!important;font-weight:700!important}
.st-key-ad-manual button p{white-space:nowrap!important}
.st-key-ad-manual button *{color:#0050c8!important;-webkit-text-fill-color:#0050c8!important;font-weight:700!important}
.pd-faixa{border-radius:12px;padding:12px 16px;font-size:13.5px;font-weight:600;margin:6px 0 4px}
.chip-so-sacas{display:inline-block;background:#eaf3ff;color:#0050c8;border:1px solid #cfe2ff;border-radius:999px;padding:1px 8px;font-size:11px;font-weight:700;margin-left:6px;vertical-align:middle;white-space:nowrap}
.pd-faixa.azul{background:#eaf3ff;color:#0050c8}.pd-faixa.amarelo{background:#fdf0d5;color:#7a4f00}.pd-faixa.verde{background:#e3f6ee;color:#0f7b5f}
.pd-ins{padding:12px 0;border-bottom:1px solid #edf0f5}.pd-ins:last-child{border-bottom:0}
.pd-ins-top{display:flex;justify-content:space-between;font-size:14px;color:#14213d}.pd-ins-top span{font-weight:700}
.pd-barra{height:8px;background:#eef2f7;border-radius:999px;margin:8px 0 6px;overflow:hidden}.pd-barra span{display:block;height:100%;background:#0a6cff;border-radius:999px}
.pd-ins-sub{font-size:12.5px;color:#5f6b7d;font-weight:600}
.st-key-ad-box-pd-filtros label,.st-key-ad-box-pd-filtros label *,.st-key-ad-box-pd-filtros [data-baseweb='select'] *{font-weight:700!important}
.st-key-ad-pd-limpar button,.st-key-ad-pd-xlsx button{background:#e6f0ff!important;color:#0050c8!important;border:0!important;border-radius:999px!important;min-height:36px!important;font-weight:700!important;box-shadow:none!important}
.st-key-ad-pd-limpar button *,.st-key-ad-pd-xlsx button *{color:#0050c8!important;-webkit-text-fill-color:#0050c8!important;font-weight:700!important;font-size:13px!important}
.st-key-ad-pd-limpar button p{white-space:nowrap!important}
.st-key-ad-pd-xlsx{margin-top:12px}.st-key-ad-pd-xlsx button{width:auto!important;min-height:32px!important;height:32px!important;padding:0 16px!important}
.st-key-ad-env-xlsx{margin-top:12px}
.st-key-ad-env-xlsx button{background:#e6f0ff!important;color:#0050c8!important;border:0!important;border-radius:999px!important;min-height:32px!important;height:32px!important;padding:0 16px!important;font-size:13px!important;font-weight:700!important;box-shadow:none!important;width:auto!important}
.st-key-ad-env-xlsx button *{color:#0050c8!important;-webkit-text-fill-color:#0050c8!important;font-size:13px!important;font-weight:700!important}
.st-key-ad-env-xlsx button [data-testid='stIconMaterial']{font-size:16px!important}
.st-key-ad-env-xlsx button:hover{background:#d6e7ff!important}
[data-baseweb='popover'] *:not([data-testid='stIconMaterial']),[data-baseweb='tag'] *,[data-baseweb='menu'] *{font-family:Montserrat,sans-serif!important}
.js-plotly-plot .plotly text{font-family:Montserrat,sans-serif!important}
.ad-mes{display:inline-block;background:#e6f0ff;color:#0050c8;font-weight:700;font-size:13px;border-radius:999px;padding:7px 16px}
section[data-testid="stSidebar"]{width:248px!important;min-width:248px!important;max-width:248px!important;transform:none!important;visibility:visible!important}
section[data-testid="stSidebar"]>div:first-child{background:#fff!important;border-right:1px solid var(--linha);padding:18px 12px!important}
.material-symbols-rounded{font-family:"Material Symbols Rounded"!important;font-weight:400;font-style:normal;line-height:1;letter-spacing:normal;text-transform:none;white-space:nowrap;-webkit-font-feature-settings:'liga';font-feature-settings:'liga'}
.ad-logo{text-align:center;margin:30px 0 14px}
.ad-logo img{height:30px}
.ad-logo div{font-size:13px;font-weight:600;color:var(--texto);margin-top:2px}
.ad-sec{font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:#8d98ab;padding:16px 10px 4px;line-height:1.2}
.ad-rodape{height:1px;background:var(--linha);margin:18px 6px 8px}
[data-testid="stSidebar"] [data-testid="stButton"] button{justify-content:flex-start!important;border:0!important;background:transparent!important;
  color:#33415c!important;font-weight:500!important;font-size:13.5px!important;min-height:36px!important;height:36px;border-radius:9px!important;box-shadow:none!important;padding:0 10px!important}
[data-testid="stSidebar"] [data-testid="stButton"] button>div{justify-content:flex-start!important;width:100%;gap:10px}
[data-testid="stSidebar"] [data-testid="stButton"] button p{text-align:left!important}
[data-testid="stSidebar"] [data-testid="stButton"] button:hover{background:var(--fundo)!important;color:var(--texto)!important}
[data-testid="stSidebar"] [data-testid="stButton"] button[kind="primary"]{background:var(--azul-bg)!important;color:var(--azul)!important;font-weight:600!important}
[data-testid="stSidebar"] [data-testid="stButton"] button[kind="primary"] *{color:var(--azul)!important}
[data-testid="stSidebar"] [data-testid="stVerticalBlock"]{gap:2px!important}
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"]{margin-bottom:0!important}
.ad-trilha{font-size:13px;color:var(--texto-2);padding-top:9px}
.ad-trilha b{color:var(--azul);font-weight:600}
.ad-user{display:flex;align-items:center;justify-content:flex-end;gap:12px;padding-top:2px}
.ad-user-menu{justify-content:flex-start;padding:4px 10px 10px}
.ad-sino{position:relative;color:var(--texto-2);font-size:13px;display:flex;align-items:center;gap:4px}
.ad-sino .n{background:var(--vermelho);color:#fff;border-radius:999px;font-size:10px;font-weight:700;padding:1px 6px}
.ad-av{width:34px;height:34px;border-radius:50%;background:var(--azul);color:#fff;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:700}
.ad-nome{font-size:12.5px;font-weight:600;color:var(--texto);line-height:1.2}
.ad-nome span{display:block;font-weight:400;color:var(--texto-2);font-size:11.5px}
.ad-topo-linha{height:1px;background:var(--linha);margin:8px 0 18px}
.ad-h1{font-size:24px;font-weight:700;color:var(--texto);margin:0 0 2px}
.ad-sub{font-size:13.5px;color:var(--texto-2);margin:0 0 18px}
.ad-card{background:#fff;border:1px solid var(--linha);border-radius:14px;padding:16px 18px}
.ad-kpi{display:flex;gap:12px;align-items:flex-start}
.ad-kpi .ic{width:38px;height:38px;border-radius:10px;background:var(--azul-bg);color:var(--azul);display:flex;align-items:center;justify-content:center;font-size:20px;flex:0 0 38px}
.ad-kpi .l{font-size:12.5px;color:var(--texto-2)}
.ad-kpi .v{font-size:24px;font-weight:700;color:var(--texto);line-height:1.15;margin:2px 0}
.ad-tag{display:inline-block;border-radius:6px;padding:2px 7px;font-size:11.5px;font-weight:600}
.ad-tag.up{background:var(--verde-bg);color:var(--verde)}.ad-tag.down{background:var(--vermelho-bg);color:var(--vermelho)}
.ad-tag.neu{background:var(--fundo);color:var(--texto-2)}.ad-tag.warn{background:var(--amarelo-bg);color:var(--amarelo)}
.ad-tit{font-size:15px;font-weight:600;color:var(--texto);margin:0 0 8px;display:flex;align-items:center;justify-content:space-between}
.ad-tit span{font-size:12px;font-weight:400;color:var(--texto-2)}
[class*="st-key-ad-box-"]{background:#fff;border:1px solid var(--linha);border-radius:14px;padding:16px 18px!important}
[class*="st-key-ad-acao-"] [data-testid="stButton"] button{justify-content:space-between!important;width:100%;background:#fff!important;border:1px solid var(--linha)!important;
  color:var(--texto)!important;border-radius:10px!important;min-height:44px!important;font-weight:500!important}
[class*="st-key-ad-acao-"] [data-testid="stButton"] button:hover{border-color:var(--azul)!important;color:var(--azul)!important}
[class*="st-key-ad-acao-"] [data-testid="stButton"] button>div{justify-content:flex-start!important;width:100%;gap:10px}
.ad-tab{width:100%;border-collapse:collapse;font-size:13px}
.ad-tab th{text-align:left;font-size:11.5px;font-weight:600;color:var(--texto-2);padding:9px 10px;background:var(--fundo);border-bottom:1px solid var(--linha)}
.ad-tab td{padding:10px;border-bottom:1px solid var(--linha);color:var(--texto)}
.ad-tab tr:last-child td{border-bottom:0}
.ad-tab td.n,.ad-tab th.n{text-align:right;font-variant-numeric:tabular-nums}
.ad-pill{display:inline-block;border-radius:999px;padding:3px 10px;font-size:11.5px;font-weight:600;white-space:nowrap}
.ad-pill.azul{background:var(--azul-bg);color:#0050c8}.ad-pill.verde{background:var(--verde-bg);color:var(--verde)}
.ad-pill.amarelo{background:var(--amarelo-bg);color:var(--amarelo)}.ad-pill.cinza{background:#eef0f3;color:#5b6472}
.ad-vazio{font-size:13px;color:var(--texto-2);padding:14px 0}
[data-testid="stMain"] [data-testid="stButton"] button[kind="primary"],[data-testid="stMain"] [data-testid="stFormSubmitButton"] button,
[data-testid="stMain"] [data-testid="stDownloadButton"] button[kind="primary"]{background:var(--azul)!important;border:0!important;color:#fff!important;border-radius:10px!important;font-weight:600!important}
[data-testid="stMain"] [data-testid="stButton"] button[kind="primary"]:hover{background:#0057d1!important}
.ad-ajuda{display:flex;gap:14px}
.ad-ajuda .ic{width:44px;height:44px;border-radius:12px;background:var(--azul-bg);color:var(--azul);display:flex;align-items:center;justify-content:center;font-size:24px;flex:0 0 44px}
.ad-ajuda b{font-size:15px;color:var(--texto)}.ad-ajuda p{font-size:13px;color:var(--texto-2);margin:2px 0 10px}
</style>
"""



_CSS_MOLDURA = """
<style>
html body [data-testid="stApp"] .material-symbols-rounded,
html body [data-testid="stApp"] [data-testid="stIconMaterial"]{font-family:"Material Symbols Rounded"!important;font-weight:400!important}
html body section[data-testid="stSidebar"] [data-testid="stButton"] button{justify-content:flex-start!important;border:0!important;background:transparent!important;
  color:#33415c!important;font-weight:500!important;font-size:13.5px!important;min-height:36px!important;height:36px!important;border-radius:9px!important;box-shadow:none!important;padding:0 10px!important}
html body section[data-testid="stSidebar"] [data-testid="stButton"] button *{color:inherit!important;-webkit-text-fill-color:currentColor!important;font-size:13.5px!important;font-weight:inherit!important}
html body section[data-testid="stSidebar"] [data-testid="stButton"] button{-webkit-text-fill-color:currentColor!important}
html body section[data-testid="stSidebar"] [data-testid="stButton"] button p{white-space:nowrap!important;letter-spacing:normal!important;line-height:1.2!important}
html body [data-testid="stMain"] .ad-trilha,html body [data-testid="stMain"] .ad-nome,html body [data-testid="stMain"] .ad-sino{-webkit-text-fill-color:currentColor!important}
html body section[data-testid="stSidebar"] [data-testid="stButton"] button:hover{background:#f5f8fc!important;color:#14213d!important}
html body section[data-testid="stSidebar"] [data-testid="stButton"] button[kind="primary"]{background:#eaf3ff!important;color:#006aff!important;font-weight:600!important}
html body section[data-testid="stSidebar"] [data-testid="stButton"] button [data-testid="stIconMaterial"]{font-size:18px!important}
html body section[data-testid="stSidebar"]>div:first-child{background:#fff!important}
</style>
"""
# ---------------------------------------------------------------------------
# utilidades
# ---------------------------------------------------------------------------

def _fmt(n) -> str:
    return f"{int(round(float(n or 0))):,}".replace(",", ".")


def _e(v) -> str:
    return html.escape(str(v))


def _e1(v) -> str:
    """Como _e, mas em uma linha só: quebras de linha (parágrafos do e-mail) viram espaço.

    Linha em branco dentro do HTML encerra o bloco no markdown do Streamlit e o
    texto "vaza" para fora da tabela.
    """
    return html.escape(" ".join(str(v).split()))


def _md(h: str) -> None:
    st.markdown(h, unsafe_allow_html=True)


def _ir(pagina: str, sub: str | None = None) -> None:
    st.session_state[CHAVE] = pagina
    if sub is not None:
        st.session_state[CHAVE_SUB] = sub
    st.rerun()


@functools.lru_cache(maxsize=4)
def _img_b64(nome: str) -> str:
    caminho = os.path.join(os.path.dirname(os.path.abspath(__file__)), nome)
    if not os.path.exists(caminho):
        return ""
    with open(caminho, "rb") as f:
        return base64.b64encode(f.read()).decode()


def _pill(status: str) -> str:
    rot, cls = STATUS.get(str(status).upper(), (str(status).title(), "cinza"))
    return f"<span class='ad-pill {cls}'>{_e(rot)}</span>"


def _kpi(icone: str, rotulo: str, valor: str, tag: str = "", tag_cls: str = "neu") -> str:
    t = f"<span class='ad-tag {tag_cls}'>{_e(tag)}</span>" if tag else ""
    return (f"<div class='ad-card ad-kpi'><div class='ic'>{icone}</div><div>"
            f"<div class='l'>{_e(rotulo)}</div><div class='v'>{valor}</div>{t}</div></div>")


# ícones em SVG simples (traço), sem baixar fonte extra
_IC = {
    "saca": "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'><path d='M9 3c1 2 5 2 6 0M9 3 8 7c-3 2-4 6-4 10 0 3 4 4 8 4s8-1 8-4c0-4-1-8-4-10l-1-4M8 7h8'/></svg>",
    "caixa": "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.8' stroke-linejoin='round'><path d='m12 3 8 4.5v9L12 21l-8-4.5v-9z'/><path d='m4 7.5 8 4.5 8-4.5M12 12v9'/></svg>",
    "retorno": "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'><path d='M4 12a8 8 0 0 1 14-5.3L20 9M20 4v5h-5M20 12a8 8 0 0 1-14 5.3L4 15M4 20v-5h5'/></svg>",
    "dinheiro": "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.8' stroke-linecap='round'><rect x='3' y='6' width='18' height='12' rx='2'/><circle cx='12' cy='12' r='2.5'/></svg>",
    "taxa": "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='1.8' stroke-linecap='round'><path d='M4 20 20 4'/><circle cx='7' cy='7' r='2.5'/><circle cx='17' cy='17' r='2.5'/></svg>",
}


def _cabecalho(titulo: str, sub: str) -> None:
    _md(f"<div class='ad-h1'>{_e(titulo)}</div><div class='ad-sub'>{_e(sub)}</div>")


def _layout_plotly(fig: go.Figure, altura: int = 260) -> go.Figure:
    fig.update_layout(
        height=altura, margin=dict(l=6, r=6, t=6, b=6), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Montserrat, sans-serif", size=11, color="#66728a"),
        legend=dict(orientation="h", y=1.12, x=1, xanchor="right", font=dict(size=11)),
        hoverlabel=dict(font_family="Montserrat"),
        separators=",.",  # formato brasileiro: 3.500 e 12,5
    )
    fig.update_xaxes(showgrid=False, linecolor="#e6ebf3")
    fig.update_yaxes(gridcolor="#eef2f7", zeroline=False)
    return fig


# ---------------------------------------------------------------------------
# dados (todos derivados das funções já em cache do data_processing)
# ---------------------------------------------------------------------------

def _retornos() -> pd.DataFrame:
    """Uma linha por devolução, com quantidades declaradas por tipo."""
    devs = dp.devolucoes_df()
    if devs.empty:
        return devs
    its = dp.itens_df()
    df = devs.copy()
    if not its.empty:
        piv = its.pivot_table(index="id_devolucao", columns="tipo", values="qtd_declarada",
                              aggfunc="sum", fill_value=0)
        df = df.merge(piv, left_on="id", right_index=True, how="left")
    for t in TIPOS:
        df[t] = pd.to_numeric(df[t], errors="coerce").fillna(0).astype(int) if t in df.columns else 0
    df["qtd"] = df[TIPOS].sum(axis=1)
    return df.sort_values("dt_criacao", ascending=False)


def _recebidos() -> pd.DataFrame:
    """Itens efetivamente recebidos no CD: tipo, q, dt, destino."""
    devs, its = dp.devolucoes_df(), dp.itens_df()
    if devs.empty or its.empty:
        return pd.DataFrame(columns=["tipo", "q", "dt", "destino"])
    d = devs[devs["status"].isin(dp.STATUS_RECEBIDOS)].copy()
    d["dt"] = d["dt_recebimento"].fillna(d["dt_criacao"])
    it = its.merge(d[["id", "dt", "destino"]], left_on="id_devolucao", right_on="id")
    it["q"] = pd.to_numeric(it["qtd_recebida"], errors="coerce").fillna(it["qtd_declarada"]).clip(lower=0)
    return it[["tipo", "q", "dt", "destino"]]


def _pendentes() -> pd.DataFrame:
    p = dp.pendencias_df()
    if p.empty:
        return p
    pr = dp.precos()
    p = p.copy()
    p["valor"] = p["pendente"] * p["tipo"].map(lambda t: float(pr.get(t, 0) or 0))
    return p


# ---------------------------------------------------------------------------
# moldura: menu lateral + barra superior
# ---------------------------------------------------------------------------

def _sidebar(user: dict, pagina: str, logout) -> None:
    with st.sidebar:
        logo = _img_b64("image_logo_loggi_azul.png")
        img = f'<img src="data:image/png;base64,{logo}" alt="Loggi">' if logo else "Loggi"
        _md(f"<div class='ad-logo'>{img}</div>")
        for secao, itens in _menu():
            _md(f"<div class='ad-sec'>{_e(secao)}</div>")
            for nome, icone in itens:
                if st.button(nome, icon=icone, key=f"ad-nav-{nome}", width="stretch",
                             type="primary" if nome == pagina else "secondary"):
                    st.session_state.pop(CHAVE_SUB, None)
                    _ir(nome)
        _md("<div class='ad-rodape'></div>")
        nome = str(user.get("nome", "")).strip()
        ini = "".join(x[0] for x in nome.split()[:2]).upper() or "?"
        papel = PAPEL_PERFIL.get(_perfil()) or f"Base {user.get('destino', '')}"
        _md(f"<div class='ad-user ad-user-menu'><div class='ad-av'>{_e(ini)}</div><div class='ad-nome'>{_e(nome)}"
            f"<span>{_e(papel)}</span></div></div>")
        if st.button("Atualizar dados", icon=":material/refresh:", key="ad-atualizar", width="stretch"):
            dados.limpar_cache()
            st.rerun()
        if st.button("Sair", icon=":material/logout:", key="ad-sair", width="stretch"):
            st.session_state.pop(CHAVE, None)
            logout()
            st.rerun()


def _barra_topo(user: dict, pagina: str, logout) -> None:
    c1, c2, c3 = st.columns([1.3, 1.6, 1.3], vertical_alignment="center")
    c1.markdown(f"<div class='ad-trilha'>Portal Leves / <b>{_e(pagina)}</b></div>", unsafe_allow_html=True)
    busca = c2.text_input("Buscar", placeholder="Buscar movimentação, base ou romaneio",
                          label_visibility="collapsed", key="ad-busca-in", icon=":material/search:")
    if busca and busca != st.session_state.get("_ad_busca_ultima"):
        st.session_state["_ad_busca_ultima"] = busca
        st.session_state[CHAVE_BUSCA] = busca
        _ir("Retornos e romaneios")
    nome = str(user.get("nome", "")).strip()
    ini = "".join(p[0] for p in nome.split()[:2]).upper() or "?"
    with c3:
        st.markdown(
            f"<div class='ad-user'><div class='ad-av'>{_e(ini)}</div><div class='ad-nome'>{_e(nome.split(' ')[0])}"
            f"<span>Gestão de Materiais</span></div></div>", unsafe_allow_html=True)
    _md("<div class='ad-topo-linha'></div>")


# ---------------------------------------------------------------------------
# 1. Início
# ---------------------------------------------------------------------------

def _inicio() -> None:
    hc1, hc2 = st.columns([3, 1], vertical_alignment="bottom")
    with hc1:
        _cabecalho("Visão geral", "Acompanhe as movimentações e retornos de sacas e gaylords.")
    periodo = hc2.selectbox("Período", ["Últimos 30 dias", "Últimos 60 dias", "Últimos 90 dias"],
                            label_visibility="collapsed", key="ad-ini-per")
    dias = int(re.search(r"\d+", periodo).group())

    pend = _pendentes()
    rec = _recebidos()
    agora = dp.agora_sp()
    ini_mes = agora.to_period("M").start_time
    ini_ant = (agora.to_period("M") - 1).start_time
    rec_mes = rec[rec["dt"] >= ini_mes]["q"].sum() if not rec.empty else 0
    rec_ant_mesmo_ponto = rec[(rec["dt"] >= ini_ant) & (rec["dt"] < ini_ant + (agora - ini_mes))]["q"].sum() if not rec.empty else 0
    var = ((rec_mes / rec_ant_mesmo_ponto - 1) * 100) if rec_ant_mesmo_ponto else None

    saca_ab = pend.loc[pend["tipo"] == "SACA", "pendente"].sum() if not pend.empty else 0
    gay_ab = pend.loc[pend["tipo"] == "GAYLORD", "pendente"].sum() if not pend.empty else 0
    custo = pend["valor"].sum() if not pend.empty else 0
    n_bases = pend["destino"].nunique() if not pend.empty else 0

    k = st.columns(4, gap="small")
    k[0].markdown(_kpi(_IC["saca"], "Sacas em aberto", _fmt(saca_ab), f"{n_bases} bases com saldo"), unsafe_allow_html=True)
    k[1].markdown(_kpi(_IC["caixa"], "Gaylords em aberto", _fmt(gay_ab), "+ mesmo nº de pallets"), unsafe_allow_html=True)
    tag = (f"{'+' if var >= 0 else ''}{var:.0f}% vs. mês anterior" if var is not None else "mês atual")
    k[2].markdown(_kpi(_IC["retorno"], "Retornados no mês", _fmt(rec_mes), tag,
                       "up" if var is not None and var >= 0 else ("down" if var is not None else "neu")), unsafe_allow_html=True)
    k[3].markdown(_kpi(_IC["dinheiro"], "Custo pendente", dp.fmt_brl(custo), "em aberto", "warn"), unsafe_allow_html=True)

    st.write("")
    g1, g2 = st.columns([2.2, 1], gap="medium")
    with g1, st.container(key="ad-box-mov"):
        env = dp.envios_df()
        corte = agora.normalize() - pd.Timedelta(days=dias - 1)
        e = env[(env["dt"] >= corte) & (env["tipo"].isin(["SACA", "GAYLORD"]))] if not env.empty else env
        _md(f"<div class='ad-tit'>Envios por dia (sacas e gaylords)<span>{_e(periodo.lower())}</span></div>")
        if e.empty:
            _md("<div class='ad-vazio'>Sem envios no período.</div>")
        else:
            serie = e.groupby([e["dt"].dt.normalize(), "tipo"])["total"].sum().unstack(fill_value=0)
            serie = serie.reindex(pd.date_range(corte, agora.normalize()), fill_value=0)
            fig = go.Figure()
            for t in ["SACA", "GAYLORD"]:
                if t in serie.columns:
                    fig.add_trace(go.Scatter(x=serie.index, y=serie[t], name=NOME[t], mode="lines",
                                             line=dict(color=COR[t], width=2.4, shape="spline"),
                                             fill="tozeroy" if t == "SACA" else None,
                                             fillcolor="rgba(0,106,255,.08)"))
            fig.update_xaxes(tickformat="%d %b")
            st.plotly_chart(_layout_plotly(fig, 250), width="stretch", config={"displayModeBar": False})
    with g2, st.container(key="ad-box-acoes"):
        _md("<div class='ad-tit'>Ações rápidas</div>")
        acoes = [
            ("Receber devoluções no CD", ":material/inbox:", "Recebimentos", None),
            ("Registrar devolução de uma base", ":material/assignment_return:", "Devolução", None),
            ("Consultar retornos e romaneios", ":material/assignment_return:", "Retornos e romaneios", None),
            ("Consultar bases", ":material/store:", "Bases e usuários", None),
        ]
        for i, (rot, ic, pag, sub) in enumerate(acoes):
            with st.container(key=f"ad-acao-{i}"):
                if st.button(rot, icon=ic, key=f"ad-acao-btn-{i}", width="stretch"):
                    _ir(pag, sub)

    st.write("")
    with st.container(key="ad-box-ult"):
        _md("<div class='ad-tit'>Últimos retornos<span>10 mais recentes</span></div>")
        _tabela_retornos(_retornos().head(10))


def _tabela_retornos(df: pd.DataFrame) -> None:
    if df.empty:
        _md("<div class='ad-vazio'>Nenhum retorno encontrado.</div>")
        return
    tem_local = "local_devolucao" in df.columns and df["local_devolucao"].astype(str).str.strip().ne("").any()
    linhas = []
    for _, r in df.iterrows():
        dt = r.get("dt_criacao")
        data = dt.strftime("%d/%m/%Y") if pd.notna(dt) else ""
        itens = " · ".join(f"{_fmt(r[t])} {NOME[t].lower()}" for t in TIPOS if r[t])
        local = str(r.get("local_devolucao") or "").split(" - ")[0].strip()
        linhas.append(
            f"<tr><td>{_e(data)}</td><td><b>{_e(r['id'])}</b></td><td>{_e(r['destino'])}</td>"
            + (f"<td>{('→ ' + _e(local)) if local else '—'}</td>" if tem_local else "") + f"<td>{_e(itens or '—')}</td><td class='n'>{_fmt(r['qtd'])}</td>"
            f"<td>{_pill(r['status'])}</td></tr>")
    cab_destino = "<th>Destino</th>" if tem_local else ""
    _md("<table class='ad-tab'><thead><tr><th>Data</th><th>Romaneio</th><th>Origem (base)</th>" + cab_destino
        + "<th>Material</th><th class='n'>Quantidade</th><th>Status</th></tr></thead><tbody>"
        + "".join(linhas) + "</tbody></table>")


# ---------------------------------------------------------------------------
# 2. Recebimentos (gravação pelas mesmas funções do page_4)
# ---------------------------------------------------------------------------

def _titulo_grande(titulo: str, sub: str) -> None:
    _md(f"<div class='ad-h1' style='font-size:27px;font-weight:700'>{_e(titulo)}</div>"
        f"<div class='ad-sub' style='font-weight:700'>{_e(sub)}</div>")


def _registrar(scan_id, scan_token) -> None:
    _titulo_grande("Recebimento de devoluções", "Receba no CD as devoluções que chegaram.")
    msg = st.session_state.pop("_ad_rec_msg", None)
    if msg:
        (st.warning if msg[0] == "aviso" else st.success)(msg[1])
    _receber(scan_id, scan_token)


def _receber(scan_id, scan_token) -> None:
    """Recebimento no CD — visual novo; gravação pelas mesmas funções do page_4."""
    from page_4 import _aguardando_recebimento, _confirmar

    user = st.session_state.get("usuario") or {}
    quem = user.get("nome", user.get("usuario", ""))
    devs = dp.devolucoes_df()
    if devs.empty:
        st.info("Nenhuma devolução registrada.")
        return

    # ---- Filtros ----
    with st.container(key="ad-box-rec-filtros"):
        lista = devs[devs.apply(lambda r: _aguardando_recebimento(r.to_dict()), axis=1)].sort_values("dt_criacao")
        if lista.empty:
            st.selectbox("Devoluções em trânsito", ["Nenhuma devolução em trânsito no momento"], disabled=True,
                         key="ad-rec-vazia")
            st.success("Nenhuma devolução aguardando recebimento.")
            return
        # Valor declarado de cada devolução (quantidade × preço do insumo), para conferência.
        pr_rec = dp.precos()
        its_all = dp.itens_df()
        its_all = its_all[its_all["id_devolucao"].isin(set(lista["id"]))] if not its_all.empty else its_all
        valor_dev = ({} if its_all.empty else
                     (its_all["qtd_declarada"] * its_all["tipo"].map(lambda t: float(pr_rec.get(str(t).upper(), 0) or 0)))
                     .groupby(its_all["id_devolucao"]).sum().to_dict())
        def _mes_curto(c) -> str:
            c = str(c or "")
            return f"{dp.rotulo_mes(c)[:3]}/{c[:4]}" if len(c) == 7 else "sem mês"

        # Mês (competência) na lista: deixa claro de qual mês o recebimento vai abater.
        opcoes = {
            f"{r['id']} — {r['destino']} · {_mes_curto(r.get('comp'))} · {_fmt(r['total_declarado'])} itens · "
            f"{dp.fmt_brl(valor_dev.get(r['id'], 0))} · {STATUS.get(str(r['status']).upper(), (r['status'],))[0]}": r["id"]
            for _, r in lista.iterrows()
        }
        idx = 0
        if scan_id and scan_id in set(lista["id"].astype(str)):
            idx = list(opcoes.values()).index(scan_id)
        escolha = st.selectbox("Devoluções em trânsito", list(opcoes.keys()), index=idx, key="ad-rec-dev")

    dev = devs[devs["id"] == opcoes[escolha]].iloc[0].to_dict()
    if scan_id and dev["id"] == scan_id and scan_token and str(dev.get("token", "")) != scan_token:
        st.error("Token inválido para esta devolução. Verifique o QR.")
        return

    its = dp.itens_da_devolucao(dev["id"])
    ordem = {t: i for i, t in enumerate(TIPOS)}
    itens = sorted(({"tipo": str(r["tipo"]).upper(), "qtd_declarada": int(r["qtd_declarada"]),
                     "qtd_recebida": r.get("qtd_recebida")} for _, r in its.iterrows()),
                   key=lambda x: ordem.get(x["tipo"], 9))
    total_decl = sum(i["qtd_declarada"] for i in itens)
    aguardando = _aguardando_recebimento(dev)

    # ---- Cabeçalho da devolução ----
    comp = str(dev.get("competencia", "") or "")
    comp_txt = dp.rotulo_mes(comp) if len(comp) == 7 else "—"
    dt = dev.get("dt_criacao")
    emissao = dt.strftime("%d/%m/%Y %H:%M") if pd.notna(dt) else str(dev.get("data_criacao", ""))
    pill = (_pill("EM_TRANSITO").replace("Em trânsito", "Em conferência") if aguardando else _pill(dev.get("status")))
    meta = [("Operação", dev.get("usuario", "") or "—"), ("Destino", dev.get("destino", "") or "—"),
            ("Placa", dev.get("placa") or "—"), ("Emissão", emissao), ("Competência", comp_txt)]
    st.write("")
    with st.container(key="ad-box-rec-dev"):
        _md(f"<div class='rc-id'><span>{_e(dev['id'])}</span>{pill}</div>"
            "<div class='rc-meta'>" + "".join(
                f"<div><div class='rc-l'>{_e(l)}</div><div class='rc-v'>{_e(v)}</div></div>" for l, v in meta)
            + "</div>")
        if dev.get("local_devolucao"):
            st.caption(f"Local de devolução: {dev.get('local_devolucao')}")
        # Fotos que o Leve anexou ao registrar (vão por e-mail para o materiais@).
        try:
            em_f = pd.DataFrame(dados.ler_emails())
            if not em_f.empty:
                em_f = em_f[(em_f["tipo"] == "fotos_devolucao") & em_f["assunto"].astype(str).str.endswith(str(dev["id"]))]
            if not em_f.empty:
                r_f = em_f.iloc[-1]
                dt_f = pd.to_datetime(r_f["data"], errors="coerce")
                _md(f"<div class='pd-faixa azul'>📷 <b>{_e(r_f['itens'])} foto(s)</b> enviada(s) por e-mail"
                    + (f" em {dt_f:%d/%m às %H:%M}" if pd.notna(dt_f) else "")
                    + f" para materiais@loggi.com. No Gmail, busque por <b>{_e(dev['id'])}</b>.</div>")
        except Exception:  # noqa: BLE001
            pass

    # ---- Já recebida: só consulta ----
    if not aguardando:
        quando = f" em {dev.get('data_recebimento', '')}" if dev.get("data_recebimento") else ""
        por = f" por {dev.get('recebido_por', '')}" if dev.get("recebido_por") else ""
        st.info(f"Esta devolução já foi recebida{quando}{por}.")
        linhas = "".join(
            f"<tr><td>{_e(NOME.get(i['tipo'], i['tipo']).upper())}</td><td class='b'>{_fmt(i['qtd_declarada'])}</td>"
            f"<td class='b'>{'—' if pd.isna(i['qtd_recebida']) or i['qtd_recebida'] is None else _fmt(i['qtd_recebida'])}</td></tr>"
            for i in itens)
        _md("<div class='ad-grade'><table class='ad-t2'><thead><tr><th>Insumo</th><th>Declarado</th><th>Recebido</th></tr></thead>"
            f"<tbody>{linhas}</tbody></table></div>")
        return

    # ---- Itens declarados  |  Contar e confirmar ----
    st.write("")
    c1, c2 = st.columns([1.35, 1], gap="medium")
    with c1, st.container(key="ad-box-rec-decl"):
        pr_un = dp.precos()
        unit = {i["tipo"]: float(pr_un.get(i["tipo"], 0) or 0) for i in itens}
        valor_decl = sum(i["qtd_declarada"] * unit[i["tipo"]] for i in itens)
        _md("<div class='ad-tit'>Itens declarados<span>conforme o romaneio</span></div>"
            "<table class='ad-t2'><thead><tr><th>Insumo</th><th>Quantidade</th><th>Custo unitário</th>"
            "<th>Valor total</th></tr></thead><tbody>"
            + "".join(f"<tr><td>{_e(NOME.get(i['tipo'], i['tipo']).upper())}</td><td class='b'>{_fmt(i['qtd_declarada'])}</td>"
                      f"<td>{dp.fmt_brl(unit[i['tipo']])}</td><td class='b'>{dp.fmt_brl(i['qtd_declarada'] * unit[i['tipo']])}</td></tr>"
                      for i in itens)
            + f"<tr class='tot'><td>Total declarado</td><td>{_fmt(total_decl)}</td><td></td>"
              f"<td>{dp.fmt_brl(valor_decl)}</td></tr></tbody></table>")
        st.write("")
        if st.button("Aceitar o declarado sem contar", icon=":material/done_all:", key=f"ad-rec-aceitar-{dev['id']}",
                     width="stretch"):
            _confirmar(dev, [{"tipo": i["tipo"], "qtd_declarada": i["qtd_declarada"]} for i in itens], None, quem)
            st.session_state["_ad_rec_msg"] = ("ok", f"Recebimento de {dev['id']} confirmado (declarado aceito).")
            st.rerun()
    with c2, st.container(key="ad-box-rec-contar"):
        _md("<div class='ad-tit'>Contar e confirmar<span>ajuste se a contagem for diferente</span></div>")
        with st.form(f"ad-rec-form-{dev['id']}", border=False, enter_to_submit=False):
            recebidos = {}
            for i in itens:
                recebidos[i["tipo"]] = st.number_input(
                    f"{NOME.get(i['tipo'], i['tipo']).upper()} recebidos", min_value=0,
                    max_value=int(i["qtd_declarada"]), step=1, value=int(i["qtd_declarada"]),
                    key=f"ad-rec-q-{dev['id']}-{i['tipo']}",
                    help="Não pode passar da quantidade declarada no romaneio.")
            ok = st.form_submit_button("Confirmar recebimento", icon=":material/check:", type="primary")
        if ok:
            try:
                status = _confirmar(dev, [{"tipo": i["tipo"], "qtd_declarada": i["qtd_declarada"]} for i in itens],
                                    recebidos, quem)
            except ValueError as exc:
                st.error(str(exc))
            else:
                msg = ("Recebido com divergência entre declarado e contado." if status == dp.STATUS_DIVERGENTE
                       else "Recebimento conferido — quantidades batem.")
                st.session_state["_ad_rec_msg"] = ("aviso" if status == dp.STATUS_DIVERGENTE else "ok", f"{dev['id']}: {msg}")
                st.rerun()


# ---------------------------------------------------------------------------
# Devolução (registro em nome de uma base) — regras iguais às do page_3
# ---------------------------------------------------------------------------

def _dev_acima_do_saldo(destino: str, mes: str, itens: list[dict]) -> list[tuple]:
    """Confere o saldo com dados frescos na hora de gravar (mesma regra do page_3)."""
    dados.limpar_cache("devolucoes", "itens")
    atual = dp.pending_mes_tipo(destino, mes)
    return [(i["tipo"], i["qtd_declarada"], int(atual.get(i["tipo"], 0)))
            for i in itens if i["qtd_declarada"] > int(atual.get(i["tipo"], 0))]


def _confirmacao_devolucao(criada: dict) -> None:
    """Quadro verde com o ID logo abaixo do botão de registrar."""
    with st.container(key="ad-dev-ok"):
        c_ok1, c_ok2 = st.columns([3, 1], vertical_alignment="center")
        c_ok1.markdown(
            f"<div class='dv-sucesso'><b>Devolução realizada com sucesso!</b>"
            f"<span>ID <strong>{_e(criada['id'])}</strong> registrado para {_e(criada['destino'])}. "
            "Baixe o romaneio e envie impresso junto com os itens.</span></div>", unsafe_allow_html=True)
        c_ok2.download_button("Baixar romaneio", criada["pdf"], file_name=f"{criada['id']}.pdf",
                              mime="application/pdf", icon=":material/description:",
                              key=f"ad-dev-okrom-{criada['id']}", width="stretch")
        if criada.get("fotos"):
            ok_f, txt_f = criada["fotos"]
            (st.caption if ok_f else st.warning)(txt_f)


MAX_FOTOS_DEV = 3


def _reduzir_foto(conteudo: bytes) -> bytes:
    """Foto em JPEG de até 1600 px no maior lado (≈200–400 KB), girada conforme o celular."""
    import io as _io

    from PIL import Image, ImageOps

    img = ImageOps.exif_transpose(Image.open(_io.BytesIO(conteudo)))
    img = img.convert("RGB")
    img.thumbnail((1600, 1600))
    out = _io.BytesIO()
    img.save(out, format="JPEG", quality=75, optimize=True)
    return out.getvalue()


def _enviar_fotos_devolucao(dev: dict, itens: list[dict], fotos, rotulo_mes: str, user: dict) -> tuple[bool, str]:
    """Manda as fotos para o time de Materiais e registra no histórico de e-mails.

    Nunca impede a devolução: em caso de erro, só devolve a mensagem de aviso.
    """
    try:
        anexos = []
        for n, f in enumerate(fotos, start=1):
            try:
                anexos.append((f"{dev['id']}_{n}.jpg", _reduzir_foto(f.getvalue()), "image/jpeg"))
            except Exception:  # noqa: BLE001 — formato que o leitor não abre: vai como veio
                anexos.append((f"{dev['id']}_{n}_{f.name}", f.getvalue(), f.type or "application/octet-stream"))
        ok, msg = emailer.enviar_fotos_devolucao(dev, itens, anexos, rotulo_mes, reply_to=user.get("email") or None)
        if not ok:
            return False, f"Devolução registrada, mas as fotos não foram enviadas: {msg}"
        try:
            dados.registrar_emails([{
                "data": dp.agora_sp().strftime("%Y-%m-%d %H:%M:%S"), "tipo": "fotos_devolucao",
                "destino": dev.get("destino", ""), "competencia": dev.get("competencia", ""),
                "para": emailer.EMAIL_COPIA_FIXA, "cc": "", "assunto": f"Fotos de devolução · {dev['id']}",
                "itens": len(anexos), "valor": "", "enviado_por": user.get("nome", "")}])
        except Exception:  # noqa: BLE001
            pass
        return True, f"📷 {len(anexos)} foto(s) enviada(s) ao time de Materiais."
    except Exception as e:  # noqa: BLE001
        return False, f"Devolução registrada, mas as fotos não foram enviadas: {e}"


def _devolucao_base() -> None:
    import uuid
    from datetime import datetime

    minha = _minha_base()
    so_ver = _perfil() == "gdl"  # GDL acompanha, mas não registra devolução
    if minha is not None:
        _titulo_grande("Registro de devoluções",
                       "Escolha o mês de referência, informe quanto vai devolver de cada insumo e gere o romaneio.")
    elif so_ver:
        _titulo_grande("Devoluções", "Saldo e devoluções de cada base. O registro de devoluções é feito pela base ou pelo administrador.")
    else:
        _titulo_grande("Registro de devoluções",
                       "Registre uma devolução em nome de uma base: escolha a operação e o mês de referência, "
                       "informe as quantidades e gere o romaneio.")
    user = st.session_state.get("usuario") or {}
    env = _da_minha_base(dp.envios_df())
    if env.empty:
        st.info("Nenhum envio registrado ainda.")
        return

    criada = st.session_state.pop("_ad_dev_criada", None)
    if criada:
        st.toast(f"Devolução {criada['id']} realizada com sucesso!", icon=":material/check_circle:")

    # ---- Filtros: operação e mês de referência ----
    ops = sorted(env["destino"].dropna().astype(str).unique(), key=str.lower)
    with st.container(key="ad-box-dev-filtros"):
        if minha is not None:
            destino = minha
        else:
            f = st.columns([1.2, 2], gap="medium", vertical_alignment="bottom")
            destino = f[0].selectbox("Operação", ops, index=None, placeholder="Escolha a operação", key="ad-dev-op")
        mes = rot = None
        if destino:
            # Admin também vê o mês anterior depois do prazo (até a cobrança dele ser registrada).
            eleg = dp.competencias_admin(destino) if _eh_admin() else dp.competencias_elegiveis(destino)
            if eleg:
                rots = {dp.rotulo_mes(m): m for m in eleg}
                # Pergunta do mês em destaque, abaixo da operação, com um cartão
                # clicável por mês (nome + prazo; o mês que está acabando avisa).
                sel_key = f"ad-dev-mes-{destino}"
                if len(rots) == 1:
                    st.session_state[sel_key] = list(rots)[0]
                elif st.session_state.get(sel_key) not in rots:
                    st.session_state[sel_key] = None
                with st.container(key="ad-box-dev-mes"):
                    _md("<div class='dev-mes-tit'>Devolução referente ao saldo de qual mês?</div>")
                    mes_atual = dp.agora_sp().to_period("M").strftime("%Y-%m")
                    # Os cartões juntos ocupam a mesma largura do campo Operação
                    # (coluna 1.2 de 3.2), alinhados à esquerda com ele.
                    n = len(rots)
                    # Admin: mesma largura do campo Operação. Leve (sem o campo): cartões mais largos,
                    # para o texto não cortar em telas menores.
                    larg = 1.17 if minha is None else 1.5
                    cols = st.columns([larg / n] * n + [max(0.6, 3.2 - larg)], gap="small")
                    for col, (rot_m, m) in zip(cols, rots.items()):
                        prazo_m = dp.prazo_devolucao(m)
                        ini_m = dp.agora_sp().normalize() + pd.Timedelta(days=1)
                        dias_m = (int(sum(1 for d in pd.date_range(ini_m, prazo_m.normalize()) if d.weekday() < 5))
                                  if prazo_m.normalize() >= ini_m else 0)
                        if m == mes_atual:
                            sub = f"Mês atual · até {prazo_m:%d/%m}"
                        elif dp.agora_sp() > prazo_m:
                            sub = ":red[Fora do prazo · só admin]"
                        else:
                            sub = (f":orange[Termina {prazo_m:%d/%m} · "
                                   + ("último dia" if dias_m == 0 else
                                      "1 dia útil" if dias_m == 1 else f"{dias_m} dias úteis") + "]")
                        col.button(f"**{rot_m}**  \n{sub}", key=f"{sel_key}-btn-{m}", width="stretch",
                                   type="primary" if st.session_state.get(sel_key) == rot_m else "secondary",
                                   on_click=lambda k=sel_key, v=rot_m: st.session_state.__setitem__(k, v))
                    escolha = st.session_state.get(sel_key)
                    if not escolha:
                        _md("<div class='dev-mes-dica'><span class='material-symbols-rounded'>touch_app</span>"
                            "Escolha o mês para ver o saldo e registrar a devolução.</div>")
                if escolha:
                    mes, rot = rots[escolha], escolha
            else:
                st.caption("Nenhum mês aberto para devolução desta operação (prazos encerrados).")

    if not destino:
        _md("<div class='pd-faixa azul'>Escolha a operação para ver o saldo a devolver.</div>")
        return

    if mes:
        prazo = dp.prazo_devolucao(mes)
        ini = dp.agora_sp().normalize() + pd.Timedelta(days=1)
        dias = int(sum(1 for d in pd.date_range(ini, prazo.normalize()) if d.weekday() < 5)) if prazo.normalize() >= ini else 0
        if dp.agora_sp() > prazo:
            _md(f"<div class='pd-faixa amarelo'>Saldo de <span class='ad-mes'>{_e(destino)}</span> em {_e(rot)} · "
                f"prazo encerrado em {prazo:%d/%m/%Y}. Registro fora do prazo, liberado só para o administrador "
                "até a cobrança do mês ser registrada.</div>")
        else:
            _md(f"<div class='pd-faixa azul'>Saldo de <span class='ad-mes'>{_e(destino)}</span> em {_e(rot)} · prazo {prazo:%d/%m/%Y} · "
                + ("falta 1 dia útil" if dias == 1 else f"faltam {dias} dias úteis") + "</div>")

        tipos_base = dp.tipos_da_base(destino, mes)
        if len(tipos_base) < len(TIPOS):
            _md(_SELO_SO_SACAS_HTML)
        resumo = dp.resumo_devolucao(destino, mes).set_index("tipo")
        pend = dp.pending_mes_tipo(destino, mes)
        # Sem valores em R$ nesta tela: só quantidades (valores ficam em Pendências/Cobranças).
        total_pend = sum(int(pend.get(t, 0)) for t in TIPOS)

        sem_envio = int(resumo["enviado"].sum()) == 0 if "enviado" in resumo else True
        if sem_envio:
            _md(f"<div class='pd-faixa amarelo'>Ainda não há envios de {_e(rot)} para {_e(destino)}. "
                "O saldo aparece assim que os envios do mês forem lançados na planilha.</div>")
        elif not any(int(pend.get(t, 0)) > 0 for t in TIPOS):
            _md(f"<div class='pd-faixa verde'>Nada a devolver: {_e(destino)} já devolveu tudo de {_e(rot)}.</div>")
            if criada:
                _confirmacao_devolucao(criada)
        elif so_ver:
            st.write("")
            cols = st.columns(4, gap="medium")
            for col, t in zip(cols[:3], TIPOS):
                saldo = int(pend.get(t, 0))
                envi = int(resumo.loc[t, "enviado"]) if t in resumo.index else 0
                dev = int(resumo.loc[t, "em_transito"] + resumo.loc[t, "recebido"]) if t in resumo.index else 0
                if t not in tipos_base:
                    with col, st.container(key=f"ad-dev-card-{t}"):
                        _card_nao_se_aplica(t)
                    continue
                with col, st.container(key=f"ad-dev-card-{t}"):
                    _md(f"<div class='dv-nome'>{NOME[t].upper()}</div>"
                        f"<div class='dv-saldo{' zero' if saldo == 0 else ''}'>{_fmt(saldo)}</div>"
                        f"<div class='dv-sub'>pendentes · recebeu {_fmt(envi)} · já devolveu {_fmt(dev)}</div>")
            with cols[3], st.container(key="ad-dev-card-total"):
                _md(f"<div class='dv-nome'>TOTAL A DEVOLVER</div><div class='dv-saldo{' zero' if total_pend == 0 else ''}'>{_fmt(total_pend)}</div>"
                    f"<div class='dv-sub'>itens pendentes em {_e(rot)}</div>")
        else:
            st.write("")
            with st.form(f"ad-dev-form-{destino}-{mes}", border=False, enter_to_submit=False):
                cols = st.columns(4, gap="medium")
                qtds = {}
                for col, t in zip(cols[:3], TIPOS):
                    saldo = int(pend.get(t, 0))
                    envi = int(resumo.loc[t, "enviado"]) if t in resumo.index else 0
                    dev = int(resumo.loc[t, "em_transito"] + resumo.loc[t, "recebido"]) if t in resumo.index else 0
                    if t not in tipos_base:
                        with col, st.container(key=f"ad-dev-card-{t}"):
                            _card_nao_se_aplica(t)
                        continue
                    with col, st.container(key=f"ad-dev-card-{t}"):
                        _md(f"<div class='dv-nome'>{NOME[t].upper()}</div>"
                            f"<div class='dv-saldo{' zero' if saldo == 0 else ''}'>{_fmt(saldo)}</div>"
                            f"<div class='dv-sub'>pendentes · recebeu {_fmt(envi)} · já devolveu {_fmt(dev)}</div>")
                        if saldo > 0:
                            qtds[t] = st.number_input(f"Devolver ({NOME[t].lower()})", min_value=0, max_value=saldo,
                                                      step=1, value=0, key=f"ad-dev-q-{destino}-{mes}-{t}",
                                                      help=f"Máximo {saldo}: não pode passar do pendente.")
                        else:
                            _md("<div class='dv-ok'>Tudo devolvido</div>")
                with cols[3], st.container(key="ad-dev-card-total"):
                    _md(f"<div class='dv-nome'>TOTAL A DEVOLVER</div><div class='dv-saldo{' zero' if total_pend == 0 else ''}'>{_fmt(total_pend)}</div>"
                        f"<div class='dv-sub'>itens pendentes em {_e(rot)}</div>")
                c1, c2 = st.columns([1, 2], gap="medium")
                placa = c1.text_input("Placa do veículo", placeholder="ABC1D23", key=f"ad-dev-placa-{destino}")
                obs = c2.text_input("Observação (opcional)", placeholder="Alguma particularidade desta devolução",
                                    key=f"ad-dev-obs-{destino}")
                foto_obrig = _perfil() == "operacao"  # o Leve é obrigado; o admin (registro manual) não
                st.warning("**Atenção:** na foto precisam aparecer a **placa do veículo** e os **insumos carregados**.",
                           icon="📸")
                # O número muda quando o Leve responde "Não" na conferência: limpa as fotos anexadas.
                n_fotos = st.session_state.get(f"_ad_dev_fotos_n_{destino}_{mes}", 0)
                fotos_up = st.file_uploader(
                    "**Foto do veículo carregado com os insumos"
                    + (f" (obrigatória, até {MAX_FOTOS_DEV})**" if foto_obrig else f" (opcional, até {MAX_FOTOS_DEV})**"),
                    type=["jpg", "jpeg", "png", "webp"],
                    accept_multiple_files=True, key=f"ad-dev-fotos-{destino}-{mes}-{n_fotos}",
                    help="Tire a foto com o veículo carregado, mostrando a placa e os insumos que estão sendo "
                         "devolvidos. Ela vai para o time de Materiais junto com o número da devolução.")
                enviar = st.form_submit_button("Registrar devolução e gerar romaneio", icon=":material/assignment_return:",
                                               type="primary")
            if criada:
                _confirmacao_devolucao(criada)
            chave_foto = f"_ad_dev_conf_foto_{destino}_{mes}"
            itens = [{"tipo": t, "qtd_declarada": int(q)} for t, q in qtds.items() if q > 0]
            placa_norm = "".join(str(placa or "").upper().split()).replace("-", "")
            fotos_up = list(fotos_up or [])

            def _gerar_devolucao():
                if excedentes := _dev_acima_do_saldo(destino, mes, itens):
                    st.error("O saldo mudou e esta devolução passou do limite. Nada foi registrado. Saldo atual: "
                             + ", ".join(f"{NOME.get(t, t)} {_fmt(d)} (informado {_fmt(q)})" for t, q, d in excedentes))
                    return
                dev_reg = {
                    "id": dados.proximo_codigo_devolucao(), "token": uuid.uuid4().hex,
                    "data_criacao": datetime.now(dp.TZ).strftime("%Y-%m-%d %H:%M:%S"),
                    "usuario": user.get("nome", user.get("usuario", "")), "destino": destino,
                    "status": dp.STATUS_TRANSITO, "total_declarado": sum(i["qtd_declarada"] for i in itens),
                    "total_recebido": "", "data_recebimento": "", "recebido_por": "", "obs": obs,
                    "placa": placa_norm, "competencia": mes,
                }
                dados.criar_devolucao(dev_reg, itens)  # pode trocar o id em caso de concorrência
                fotos_msg = _enviar_fotos_devolucao(dev_reg, itens, fotos_up, rot, user) if fotos_up else None
                st.session_state["_ad_dev_criada"] = {
                    "id": dev_reg["id"], "destino": destino, "fotos": fotos_msg,
                    "pdf": romaneio.gerar_romaneio_pdf(dev_reg, itens, dp.base_url())}
                st.rerun()

            if enviar:
                st.session_state.pop(chave_foto, None)
                # Cada gaylord volta com 1 pallet: se os números diferem, pede uma confirmação
                # (clicar de novo com as mesmas quantidades registra normalmente).
                g_q, p_q = int(qtds.get("GAYLORD", 0) or 0), int(qtds.get("PALLET", 0) or 0)
                chave_conf = f"_ad_dev_conf_gp_{destino}_{mes}"
                assinatura = (g_q, p_q, tuple(sorted((i["tipo"], i["qtd_declarada"]) for i in itens)))
                precisa_confirmar = g_q != p_q and st.session_state.get(chave_conf) != assinatura
                if not itens:
                    st.error("Informe a quantidade de pelo menos um insumo.")
                elif foto_obrig and not fotos_up:
                    st.error("Anexe a foto do veículo carregado com os insumos para registrar a devolução.")
                elif len(fotos_up) > MAX_FOTOS_DEV:
                    st.error(f"Envie no máximo {MAX_FOTOS_DEV} fotos.")
                elif any(f.size > 15 * 1024 * 1024 for f in fotos_up):
                    st.error("Cada foto pode ter no máximo 15 MB.")
                elif not placa_norm:
                    st.error("Informe a placa do veículo.")
                elif precisa_confirmar:
                    st.session_state[chave_conf] = assinatura
                    st.warning(f"Você informou **{_fmt(g_q)} gaylord(s)** e **{_fmt(p_q)} pallet(s)**. Cada gaylord "
                               "costuma voltar com 1 pallet. Confira as quantidades. Se estiverem certas, clique em "
                               "**Registrar devolução e gerar romaneio** de novo para confirmar.")
                elif fotos_up:
                    # Antes de gerar, o Leve confere se a foto mostra a placa e os insumos.
                    st.session_state[chave_foto] = True
                else:
                    _gerar_devolucao()

            if st.session_state.get(chave_foto):
                with st.container(key="ad-dev-conf-foto"):
                    _md("<div class='dv-conf-tit'>📸 As imagens estão seguindo o parâmetro de aparecer a "
                        "placa do veículo e os insumos?</div>")
                    with st.container(horizontal=True, gap="small"):
                        sim = st.button("Sim, gerar a devolução", type="primary", icon=":material/check:",
                                        key=f"ad-dev-foto-sim-{destino}-{mes}")
                        nao = st.button("Não, refazer", icon=":material/refresh:",
                                        key=f"ad-dev-foto-nao-{destino}-{mes}")
                if nao:
                    st.session_state.pop(chave_foto, None)
                    chave_n = f"_ad_dev_fotos_n_{destino}_{mes}"
                    st.session_state[chave_n] = st.session_state.get(chave_n, 0) + 1
                    st.session_state["_ad_dev_refazer"] = True
                    st.rerun()
                if sim:
                    st.session_state.pop(chave_foto, None)
                    if not itens or not placa_norm or (foto_obrig and not fotos_up):
                        st.error("Confira as quantidades, a placa e a foto e clique em "
                                 "**Registrar devolução e gerar romaneio** de novo.")
                    else:
                        _gerar_devolucao()
            if st.session_state.pop("_ad_dev_refazer", False):
                st.info("Tire uma nova foto mostrando a **placa do veículo** e os **insumos carregados**, anexe "
                        "e clique em **Registrar devolução e gerar romaneio** de novo.", icon="📸")

    # ---- Devoluções da operação ----
    st.write("")
    devs = _retornos()
    devs = devs[devs["destino_norm"] == dp._normalizar(destino)] if not devs.empty else devs
    with st.container(key="ad-box-dev-lista"):
        _md(f"<div class='ad-tit'><div>Devoluções de <span class='ad-mes'>{_e(destino)}</span></div>"
            f"<span>{_fmt(len(devs))} registro(s)</span></div>")
        if devs.empty:
            _md("<div class='dv-vazio'><b>Nenhuma devolução registrada para esta operação.</b>"
                "<span>As devoluções registradas aqui (ou pela própria base) vão aparecer nesta lista.</span></div>")
            return
        pesos = [1.6, 1.2, 1.0, 0.8, 1.0]
        with st.container(key="ad-dev-cab"):
            h = st.columns(pesos, gap="small")
            for c, nome in zip(h, ["Registro", "Status", "Placa", "Qtd", "Anexo"]):
                c.markdown(f"<div class='dv-th'>{nome}</div>", unsafe_allow_html=True)
        for _, d in devs.head(20).iterrows():
            with st.container(key=f"ad-dev-linha-{d['id']}"):
                r = st.columns(pesos, gap="small", vertical_alignment="center")
                dt = d.get("dt_criacao")
                quando = dt.strftime("%d/%m/%Y") if pd.notna(dt) else ""
                comp = str(d.get("competencia") or "")
                comp_txt = dp.rotulo_mes(comp) if len(comp) == 7 else ""
                r[0].markdown(f"<div class='dv-td'><b>{_e(d['id'])}</b><span>{_e(quando)}{' · ' + _e(comp_txt) if comp_txt else ''}</span></div>",
                              unsafe_allow_html=True)
                r[1].markdown(f"<div class='dv-td'>{_pill_dev(d['status'])}</div>", unsafe_allow_html=True)
                r[2].markdown(f"<div class='dv-td'><b>{_e(d.get('placa') or '—')}</b></div>", unsafe_allow_html=True)
                r[3].markdown(f"<div class='dv-td'><b>{_fmt(d['total_declarado'] or d['qtd'])}</b></div>", unsafe_allow_html=True)
                its = [{"tipo": t, "qtd_declarada": int(d[t])} for t in TIPOS if d[t]]
                dd = d.to_dict()
                with r[4]:
                    st.download_button("Romaneio", data=lambda dd=dd, its=its: romaneio.gerar_romaneio_pdf(dd, its, dp.base_url()),
                                       file_name=f"{d['id']}.pdf", mime="application/pdf", icon=":material/description:",
                                       key=f"ad-dev-rom-{d['id']}", on_click="ignore")
        if len(devs) > 20:
            st.caption(f"Mostrando as 20 mais recentes de {_fmt(len(devs))}. Veja todas em Retornos e romaneios.")


def _pill_dev(status: str) -> str:
    s_ = str(status).upper()
    rot, _ = STATUS.get(s_, (str(status).title(), "cinza"))
    cls = {"CONFERIDO": "verde", "RECEBIDO": "verde", "EM_TRANSITO": "azul", "DIVERGENTE": "amarelo",
           "CANCELADO": "vermelho"}.get(s_, "cinza")
    return f"<span class='ad-pill {cls}'>{_e(rot)}</span>"


# ---------------------------------------------------------------------------
# 3. Retornos e romaneios
# ---------------------------------------------------------------------------

def _retornos_tela() -> None:
    hc1, hc2 = st.columns([3, 1], vertical_alignment="bottom")
    with hc1:
        _cabecalho("Retornos e romaneios", "Acompanhe as devoluções por base, período, material e status, e baixe os romaneios.")
    df = _retornos()
    if df.empty:
        st.info("Nenhuma devolução registrada ainda.")
        return
    hoje = dp.agora_sp().date()
    with st.container(key="ad-box-filtros"):
        f = st.columns([1.5, 1, 1.2, 1, 1.4], gap="small", vertical_alignment="bottom")
        per = f[0].date_input("Período", value=(hoje - pd.Timedelta(days=30), hoje), format="DD/MM/YYYY", key="ad-ret-per")
        mat = f[1].selectbox("Material", ["Todos"] + [NOME[t] for t in TIPOS], key="ad-ret-mat")
        bases = sorted(df["destino"].dropna().astype(str).unique())
        base = f[2].selectbox("Base (origem)", ["Todas"] + bases, key="ad-ret-base")
        stt = f[3].selectbox("Status", ["Todos"] + [v[0] for v in STATUS.values()], key="ad-ret-st")
        busca = f[4].text_input("Buscar", value=st.session_state.get(CHAVE_BUSCA, ""), key="ad-ret-busca",
                                placeholder="Romaneio, base ou placa")
    v = df
    if isinstance(per, tuple) and len(per) == 2:
        ini, fim = pd.Timestamp(per[0]), pd.Timestamp(per[1]) + pd.Timedelta(days=1)
        v = v[(v["dt_criacao"] >= ini) & (v["dt_criacao"] < fim)]
    if mat != "Todos":
        t = next(k for k, n in NOME.items() if n == mat)
        v = v[v[t] > 0]
    if base != "Todas":
        v = v[v["destino"].astype(str) == base]
    if stt != "Todos":
        cod = next(k for k, (r, _) in STATUS.items() if r == stt)
        v = v[v["status"] == cod]
    if busca:
        b = busca.strip().lower()
        v = v[v["id"].astype(str).str.lower().str.contains(b, regex=False)
              | v["destino"].astype(str).str.lower().str.contains(b, regex=False)
              | v["placa"].astype(str).str.lower().str.contains(b, regex=False)]
        st.session_state[CHAVE_BUSCA] = busca

    tot = {t: int(v[t].sum()) for t in TIPOS}
    st.write("")
    with st.container(key="ad-box-ret"):
        _md(f"<div class='ad-tit'>{_fmt(len(v))} devoluções<span>"
            + " · ".join(f"{_fmt(tot[t])} {NOME[t].lower()}" for t in TIPOS) + "</span></div>")
        _tabela_retornos(v.head(100))
        if len(v) > 100:
            st.caption(f"Mostrando 100 de {_fmt(len(v))}. Baixe o CSV para ver tudo.")
    c1, c2, c3 = st.columns([1.6, 1, 1], vertical_alignment="bottom")
    sel = c1.selectbox("Romaneio", v["id"].astype(str).tolist(), index=None, placeholder="Escolha para baixar o romaneio",
                       key="ad-ret-rom")
    if sel:
        d = v[v["id"].astype(str) == sel].iloc[0]
        itens = [{"tipo": t, "qtd_declarada": int(d[t])} for t in TIPOS if d[t]]
        c2.download_button("Baixar romaneio", romaneio.gerar_romaneio_pdf(d.to_dict(), itens, dp.base_url()),
                           file_name=f"{sel}.pdf", mime="application/pdf", icon=":material/download:", key=f"ad-rom-{sel}")
    csv = v.assign(Data=v["dt_criacao"].dt.strftime("%d/%m/%Y"))[
        ["Data", "id", "destino", "local_devolucao", "placa", "SACA", "GAYLORD", "PALLET", "status"]]
    c3.download_button("Baixar CSV", csv.to_csv(index=False).encode("utf-8-sig"), file_name="retornos.csv",
                       mime="text/csv", icon=":material/table:", key="ad-ret-csv")


# ---------------------------------------------------------------------------
# 5. Bases e usuários
# ---------------------------------------------------------------------------

def _uf(nome: str) -> str:
    m = re.search(r"\b([A-Z]{2})\b", str(nome).replace("Leve -", ""))
    return m.group(1) if m else "—"


def _bases() -> None:
    _titulo_grande("Bases e usuários", "Bases atendidas pela Loggi e as pessoas com acesso ao portal.")
    aba = st.segmented_control("Visão", ["Bases", "Usuários"], default="Bases", key="ad-bases-aba",
                               label_visibility="collapsed") or "Bases"
    if aba == "Usuários":
        _usuarios()
        return
    us = pd.DataFrame(dados.ler_usuarios())
    pend = _pendentes()
    pend_base = pend.groupby(pend["destino"].map(dp._normalizar))[["pendente", "valor"]].sum() if not pend.empty else pd.DataFrame()
    if us.empty:
        st.info("Nenhum usuário cadastrado.")
        return
    ops = us[us["perfil"].astype(str).str.lower().isin(["operacao", "operação", ""])].copy()
    ops["sig"] = ops["destino"].map(dp._normalizar)
    b = (ops.sort_values("ativo", ascending=False).groupby("sig")
         .agg(sigla=("destino", "first"), base=("nome", "first"), ativo=("ativo", "max"), usuarios=("usuario", "count")))
    b["uf"] = b["base"].map(_uf)
    b = b.join(pend_base, how="left").fillna({"pendente": 0, "valor": 0})
    busca = st.text_input("Buscar base", placeholder="Sigla ou nome da base", key="ad-bases-busca", icon=":material/search:")
    v = b
    if busca:
        s = busca.lower()
        v = b[b["sigla"].str.lower().str.contains(s, regex=False) | b["base"].str.lower().str.contains(s, regex=False)]
    v = v.sort_values("valor", ascending=False)
    linhas = "".join(
        f"<tr><td><span class='ad-mes'>{_e(x.sigla)}</span></td><td class='bs-nome'>{_e(str(x.base).replace('Leve - ', ''))}</td><td>{_e(x.uf)}</td>"
        f"<td>{_fmt(x.usuarios)}</td><td class='b'>{_fmt(x.pendente)}</td><td class='b'>{dp.fmt_brl(x.valor)}</td>"
        f"<td><span class='ad-pill {'verde' if x.ativo else 'cinza'}'>{'Ativa' if x.ativo else 'Inativa'}</span></td></tr>"
        for _, x in v.iterrows())
    with st.container(key="ad-box-bases"):
        _md(f"<div class='ad-tit'>{_fmt(len(v))} bases<span>ordenadas pelo valor em aberto</span></div>"
            "<div class='ad-grade'><table class='ad-t2 bs-t'><thead><tr><th>Sigla</th><th>Base</th><th>UF</th><th>Usuários</th>"
            "<th>Itens em aberto</th><th>Valor em aberto</th><th>Status</th></tr></thead><tbody>"
            + linhas + "</tbody></table></div>")


PERFIL_ROT = {"admin": "Administrador", "recebimento": "Recebimento", "gdl": "GDL", "operacao": "Operação"}


def _usuarios() -> None:
    """Busca e criação de usuários (gravação pelo auth.criar_usuario, igual ao page_2)."""
    import auth

    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    busca = c1.text_input("Buscar usuário", placeholder="Nome, login, base ou e-mail", key="ad-us-busca",
                          icon=":material/search:")
    novo = c2.toggle("Novo usuário", key="ad-us-novo")

    if novo:
        env = dp.envios_df()
        destinos = sorted(env["destino"].dropna().astype(str).unique()) if not env.empty else []
        with st.container(key="ad-box-us-novo"):
            _md("<div class='ad-tit'>Novo usuário<span>preencha e clique em Criar usuário</span></div>")
            with st.form("ad-us-form", clear_on_submit=True, border=False):
                a, b, c = st.columns(3, gap="medium")
                nome = a.text_input("Nome da operação", placeholder="Ex.: Leve - SP Base São Paulo")
                usuario = b.text_input("Usuário (login)", placeholder="ex.: base_sp")
                senha = c.text_input("Senha", placeholder="mínimo 6 caracteres", type="password")
                a2, b2, c2_ = st.columns(3, gap="medium")
                email = a2.text_input("E-mail (para cobrança)", placeholder="base_sp@empresa.com")
                perfil_lbl = b2.selectbox("Perfil", ["Operação", "Administrador", "Recebimento", "GDL"]
                                          if _eh_admin() else ["Operação"])
                destino = c2_.selectbox("Base (sigla)", [""] + destinos, help="Admin e Recebimento não usam base.")
                destino_livre = st.text_input("...ou digite uma sigla nova", placeholder="Só se a base ainda não aparece na lista")
                criar = st.form_submit_button("Criar usuário", icon=":material/person_add:", type="primary")
            if criar:
                perfil = {"Administrador": auth.PERFIL_ADM, "Recebimento": auth.PERFIL_RECEB,
                          "GDL": auth.PERFIL_GDL}.get(perfil_lbl, auth.PERFIL_OP)
                dest = (destino_livre or "").strip() or destino
                if perfil in (auth.PERFIL_ADM, auth.PERFIL_RECEB, auth.PERFIL_GDL) and not dest.strip():
                    dest = "*"
                ok, msg = auth.criar_usuario(usuario, senha, dest, nome, perfil, email=email)
                (st.success if ok else st.error)(msg)

    us = dados.ler_usuarios()
    if not _eh_admin():  # GDL vê e cadastra só usuários de operação
        us = [u for u in us if str(u.get("perfil", "")).lower() in ("operacao", "operação", "")]
        st.caption("Perfil GDL: você vê e cadastra apenas usuários de operação (bases).")
    if busca:
        b_ = busca.strip().lower()
        us = [u for u in us if b_ in f"{u['nome']} {u['usuario']} {u['destino']} {u.get('email', '')}".lower()]
    us = sorted(us, key=lambda u: (not u.get("ativo"), str(u.get("destino", "")).lower(), str(u.get("nome", "")).lower()))
    st.write("")
    with st.container(key="ad-box-us-lista"):
        ativos = sum(1 for u in us if u.get("ativo"))
        _md(f"<div class='ad-tit'>Usuários<span>{_fmt(len(us))} encontrado(s) · {_fmt(ativos)} ativo(s)</span></div>")
        if not us:
            _md("<div class='dv-vazio'><b>Nenhum usuário encontrado.</b><span>Tente outro termo na busca.</span></div>")
            return
        linhas = "".join(
            f"<tr><td>{_e(u['nome'] or '—')}</td><td>{_e(u['usuario'])}</td>"
            f"<td>{'<span class=ad-mes>' + _e(u['destino']) + '</span>' if u['destino'] and u['destino'] != '*' else '—'}</td>"
            f"<td>{_e(u.get('email') or '—')}</td><td>{_e(PERFIL_ROT.get(u.get('perfil'), 'Operação'))}</td>"
            f"<td><span class='ad-pill {'verde' if u.get('ativo') else 'vermelho'}'>{'Ativo' if u.get('ativo') else 'Inativo'}</span></td></tr>"
            for u in us)
        _md("<div class='ad-grade'><table class='ad-t2 us-t'><thead><tr><th>Nome</th><th>Login</th><th>Base</th>"
            "<th>E-mail</th><th>Perfil</th><th>Status</th></tr></thead><tbody>" + linhas + "</tbody></table></div>")


# ---------------------------------------------------------------------------
# 6. Indicadores
# ---------------------------------------------------------------------------

def _indicadores() -> None:
    hc1, hc2 = st.columns([3, 1], vertical_alignment="bottom")
    with hc1:
        _cabecalho("Indicadores", "Desempenho de retornos, pendências e evolução por período.")
    per = hc2.selectbox("Período", ["Últimos 3 meses", "Últimos 6 meses", "Últimos 12 meses"], index=1,
                        label_visibility="collapsed", key="ad-ind-per")
    n = int(re.search(r"\d+", per).group())
    agora = dp.agora_sp()
    ini = (agora.to_period("M") - (n - 1)).start_time
    rec = _recebidos()
    rec = rec[rec["dt"] >= ini] if not rec.empty else rec
    env = dp.envios_df()
    env = env[env["dt"] >= ini] if not env.empty else env
    enviado = env["total"].sum() if not env.empty else 0
    retornado = rec["q"].sum() if not rec.empty else 0
    taxa = 100 * retornado / enviado if enviado else 0
    pr = dp.precos()
    evitado = sum(rec.loc[rec["tipo"] == t, "q"].sum() * float(pr.get(t, 0) or 0) for t in TIPOS) if not rec.empty else 0

    k = st.columns(4, gap="small")
    k[0].markdown(_kpi(_IC["taxa"], "Taxa de retorno", f"{taxa:.1f}%".replace(".", ","), "recebido ÷ enviado"), unsafe_allow_html=True)
    k[1].markdown(_kpi(_IC["saca"], "Sacas retornadas", _fmt(rec.loc[rec["tipo"] == "SACA", "q"].sum() if not rec.empty else 0), per.lower()), unsafe_allow_html=True)
    k[2].markdown(_kpi(_IC["caixa"], "Gaylords retornados", _fmt(rec.loc[rec["tipo"] == "GAYLORD", "q"].sum() if not rec.empty else 0), per.lower()), unsafe_allow_html=True)
    k[3].markdown(_kpi(_IC["dinheiro"], "Custo evitado", dp.fmt_brl(evitado), "itens que voltaram", "up"), unsafe_allow_html=True)

    st.write("")
    g1, g2, g3 = st.columns([1.5, 1, 1.4], gap="medium")
    with g1, st.container(key="ad-box-mes"):
        _md("<div class='ad-tit'>Retornos por mês</div>")
        if rec.empty:
            _md("<div class='ad-vazio'>Sem retornos no período.</div>")
        else:
            m = rec.assign(mes=rec["dt"].dt.to_period("M").astype(str)).groupby(["mes", "tipo"])["q"].sum().unstack(fill_value=0)
            fig = go.Figure()
            for t in ["SACA", "GAYLORD"]:
                if t in m.columns:
                    fig.add_trace(go.Bar(x=[dp.rotulo_mes(x).split("/")[0][:3].lower() for x in m.index], y=m[t],
                                         name=NOME[t], marker_color=COR[t]))
            fig.update_layout(barmode="group", bargap=.35)
            st.plotly_chart(_layout_plotly(fig, 240), width="stretch", config={"displayModeBar": False})
    with g2, st.container(key="ad-box-mat"):
        _md("<div class='ad-tit'>Retornos por material</div>")
        if rec.empty:
            _md("<div class='ad-vazio'>Sem retornos.</div>")
        else:
            t = rec.groupby("tipo")["q"].sum().reindex(TIPOS).dropna()
            fig = go.Figure(go.Pie(labels=[NOME[x] for x in t.index], values=t.values, hole=.68,
                                   marker=dict(colors=[COR[x] for x in t.index]), textinfo="percent", sort=False))
            fig.add_annotation(text=f"<b>{_fmt(t.sum())}</b><br>total", showarrow=False, font=dict(size=14, color="#14213d"))
            fig = _layout_plotly(fig, 240)
            fig.update_layout(showlegend=True, legend=dict(orientation="h", y=-0.08, x=0.5, xanchor="center", yanchor="top"),
                              margin=dict(l=6, r=6, t=6, b=30))
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    with g3, st.container(key="ad-box-top"):
        _md("<div class='ad-tit'>Top 5 bases com pendência<span>valor em aberto</span></div>")
        pend = _pendentes()
        if pend.empty:
            _md("<div class='ad-vazio'>Nenhuma pendência.</div>")
        else:
            top = pend.groupby("destino")["valor"].sum().nlargest(5).sort_values()
            fig = go.Figure(go.Bar(x=top.values, y=top.index, orientation="h", marker_color="#006aff",
                                   text=[dp.fmt_brl(v) for v in top.values], textposition="inside",
                                   insidetextanchor="end", textfont=dict(color="#ffffff", size=11)))
            fig.update_xaxes(visible=False)
            st.plotly_chart(_layout_plotly(fig, 240), width="stretch", config={"displayModeBar": False})


# ---------------------------------------------------------------------------
# telas existentes encaixadas
# ---------------------------------------------------------------------------

SIT_ACOMP = [("Nunca devolveu", "nunca"), ("Mais de 30 dias", "mais30"), ("15 a 30 dias", "q15"), ("Em dia", "emdia")]


def _situacao_dev(n_dev: int, dias) -> str:
    if n_dev == 0:
        return "Nunca devolveu"
    if dias > 30:
        return "Mais de 30 dias"
    if dias > 15:
        return "15 a 30 dias"
    return "Em dia"


def _acompanhamento() -> None:
    """Quem está devolvendo e quem parou: dias sem devolução, pendente e valor do mês, alertas."""
    import emailer

    _titulo_grande("Acompanhamento de devoluções",
                   "Quais bases estão devolvendo os insumos e quais pararam, com o impacto do mês e alerta por e-mail.")
    env = dp.envios_df()
    if env.empty:
        st.info("Nenhum envio registrado ainda.")
        return
    env = env[env["tipo"].isin(TIPOS)]
    hoje = dp.agora_sp().normalize()
    pr = dp.precos()

    # ---- Filtros: mês (vigente por padrão), situação e busca ----
    meses = sorted(env["mes"].unique(), reverse=True)
    rot_mes = {dp.rotulo_mes(m): m for m in meses}
    with st.container(key="ad-box-ac-filtros"):
        f = st.columns([1.1, 2.9, 1.4], gap="small", vertical_alignment="bottom")
        mes_rot = f[0].selectbox("Mês", list(rot_mes), index=0, key="ad-ac-mes",
                                 help="Pendente e valor são do mês escolhido: o mês anterior fecha e não é mais contabilizado.")
        mes = rot_mes[mes_rot]
        sit_slot, busca_slot = f[1], f[2]
    prazo = dp.prazo_devolucao(mes)

    bases = env.groupby("destino_norm").agg(sigla=("destino", "first"))
    devs = dp.devolucoes_df()
    if not devs.empty:
        devs = devs[devs["status"] != dp.STATUS_CANCELADO]
        dv = devs.groupby("destino_norm").agg(n_dev=("id", "count"), ult_dev=("dt_criacao", "max"))
        bases = bases.join(dv, how="left")
    else:
        bases["n_dev"], bases["ult_dev"] = 0, pd.NaT
    bases["n_dev"] = bases["n_dev"].fillna(0).astype(int)
    bases["dias"] = (hoje - pd.to_datetime(bases["ult_dev"]).dt.normalize()).dt.days
    bases["sit"] = [_situacao_dev(n, d) for n, d in zip(bases["n_dev"], bases["dias"])]

    # pendente e valor do mês escolhido (mesma conta da tela de Pendências)
    conc = dp.conciliacao(mes)
    conc = conc[conc["tipo"].isin(TIPOS)] if not conc.empty else conc
    if not conc.empty:
        pv = (conc.assign(dn=conc["destino"].map(dp._normalizar))
                  .pivot_table(index="dn", columns="tipo",
                               values="pendente_receb" if "pendente_receb" in conc else "cobravel",
                               aggfunc="sum", fill_value=0))
    else:
        pv = pd.DataFrame()
    for t_ in TIPOS:
        bases[t_] = pv[t_].reindex(bases.index).fillna(0).astype(int) if t_ in pv.columns else 0
    bases["pendente"] = bases[TIPOS].sum(axis=1)
    bases["valor"] = sum(bases[t_] * float(pr.get(t_, 0) or 0) for t_ in TIPOS)
    nomes = _nomes_operacao()
    bases["nome"] = [nomes.get(i, "") or "—" for i in bases.index]
    bases["emails"] = [dp.emails_por_destino(sg) for sg in bases["sigla"]]

    alertas = pd.DataFrame(dados.ler_alertas())
    ult_alerta = {}
    if not alertas.empty:
        alertas["dt"] = pd.to_datetime(alertas["data"], errors="coerce")
        al = alertas.dropna(subset=["dt"])
        ult_alerta = al.groupby(al["destino"].map(dp._normalizar))["dt"].max().to_dict()
    bases["ult_alerta"] = [ult_alerta.get(i) for i in bases.index]

    # ---- Cards (quantidade de bases e o valor pendente do mês em cada grupo) ----
    cont = bases["sit"].value_counts()
    val = bases.groupby("sit")["valor"].sum()
    cores = {"Nunca devolveu": "am", "Mais de 30 dias": "am", "15 a 30 dias": "", "Em dia": "vd"}
    _md("<div class='ch-cards' style='grid-template-columns:repeat(4,minmax(0,1fr))'>" + "".join(
        f"<div class='ch-card {cores[n]}'><div class='l'>{_e(n)}</div><div class='v'>{_fmt(cont.get(n, 0))}"
        f"<small>bases</small></div><div class='s'>{dp.fmt_brl(val.get(n, 0))} pendentes em {_e(mes_rot.split('/')[0].lower())}</div></div>"
        for n, _ in SIT_ACOMP) + "</div>")

    rotulos = {f"{n} ({cont.get(n, 0)})": n for n, _ in SIT_ACOMP}
    escolha = sit_slot.segmented_control("Mostrar", ["Precisam de atenção"] + list(rotulos), default="Precisam de atenção",
                                         key="ad-ac-sit") or "Precisam de atenção"
    busca = busca_slot.text_input("Buscar base", placeholder="Sigla ou nome", key="ad-ac-busca")
    v = bases
    if escolha == "Precisam de atenção":
        v = v[v["sit"].isin(["Nunca devolveu", "Mais de 30 dias", "15 a 30 dias"])]
    else:
        v = v[v["sit"] == rotulos[escolha]]
    if busca:
        b = dp._normalizar(busca)
        v = v[(v["sigla"].map(dp._normalizar) + " " + v["nome"].map(dp._normalizar)).str.contains(b, regex=False)]
    ordem_sit = {n: i for i, (n, _) in enumerate(SIT_ACOMP)}
    v = v.assign(_o=v["sit"].map(ordem_sit), _d=v["dias"].fillna(10 ** 6)).sort_values(
        ["_o", "_d", "valor"], ascending=[True, False, False])

    # ---- Lista ----
    st.write("")
    with st.container(key="ad-box-ac-lista"):
        _md(f"<div class='ad-tit'>Bases<span>{_fmt(len(v))} no filtro · pendente e valor de {_e(mes_rot)} · "
            f"total {dp.fmt_brl(v['valor'].sum())}</span></div>")
        if v.empty:
            _md("<div class='ad-vazio'>Nenhuma base nesse filtro.</div>")
        else:
            sel = {"Nunca devolveu": "nao", "Mais de 30 dias": "nao", "15 a 30 dias": "anx", "Em dia": "sim"}
            sem_email = "<span class='ch-sel nao'>Sem e-mail</span>"

            def linha(r) -> str:
                ult = r["ult_dev"].strftime("%d/%m/%Y") if pd.notna(r["ult_dev"]) else "—"
                dias = "nunca" if r["n_dev"] == 0 else f"{int(r['dias'])} dias"
                al = r["ult_alerta"].strftime("%d/%m") if r["ult_alerta"] is not None and pd.notna(r["ult_alerta"]) else "—"
                return (f"<tr><td><span class='ad-mes'>{_e(r['sigla'])}</span></td>"
                        f"<td class='o' title='{_e(r['nome'])}'>{_e(r['nome'])}</td>"
                        f"<td class='c'><span class='ch-sel {sel[r['sit']]}'>{_e(dias)}</span></td>"
                        f"<td class='c d'>{ult}</td><td class='c'>{_fmt(r['n_dev'])}</td>"
                        f"<td class='c'>{_fmt(r['SACA'])}</td><td class='c'>{_fmt(r['GAYLORD'])}</td><td class='c'>{_fmt(r['PALLET'])}</td>"
                        f"<td class='c' style='font-weight:800;color:#b42318'>{_fmt(r['pendente'])}</td>"
                        f"<td class='c' style='font-weight:800;white-space:nowrap'>{dp.fmt_brl(r['valor'])}</td>"
                        f"<td class='c d'>{al}</td>"
                        f"<td class='c'>{'—' if r['emails'] else sem_email}</td></tr>")
            _md("<table class='ch-t ac-t'><colgroup><col style='width:84px'><col><col style='width:96px'><col style='width:98px'>"
                "<col style='width:98px'><col style='width:66px'><col style='width:86px'><col style='width:76px'>"
                "<col style='width:88px'><col style='width:116px'><col style='width:76px'><col style='width:92px'></colgroup>"
                "<thead><tr><th>Base</th><th>Operação</th><th class='c'>Sem devolver</th><th class='c'>Última devolução</th>"
                "<th class='c'>Devoluções</th><th class='c'>Sacas</th><th class='c'>Gaylords</th><th class='c'>Pallets</th>"
                "<th class='c'>Pendente</th><th class='c'>Valor</th><th class='c'>Último alerta</th><th class='c'>E-mail</th></tr></thead><tbody>"
                + "".join(linha(r) for _, r in v.iterrows()) + "</tbody></table>")

    if not _eh_admin():
        return

    # ---- Alerta individual para a base ----
    st.write("")
    with st.container(key="ad-box-ac-alerta"):
        _md(f"<div class='ad-tit'>Enviar alerta para a base<span>e-mail individual com o pendente de {_e(mes_rot)}</span></div>")
        com_email = v[v["emails"].map(bool) & (v["sit"] != "Em dia")]
        if com_email.empty:
            st.caption("Nenhuma base do filtro com e-mail cadastrado para alertar.")
        else:
            opc = {f"{r['sigla']} · {r['nome']} · {'nunca devolveu' if r['n_dev'] == 0 else str(int(r['dias'])) + ' dias'}"
                   f" · {dp.fmt_brl(r['valor'])}": i for i, r in com_email.iterrows()}
            c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
            alvos = c1.multiselect("Bases", list(opc), default=[], key="ad-ac-alvos",
                                   placeholder="Escolha uma ou mais bases para alertar")
            recentes = [a for a in alvos if (lambda r: r["ult_alerta"] is not None and pd.notna(r["ult_alerta"])
                                             and (hoje - r["ult_alerta"].normalize()).days < 7)(bases.loc[opc[a]])]
            if recentes:
                st.warning("Já receberam alerta nos últimos 7 dias: " + ", ".join(a.split(" · ")[0] for a in recentes))
            if c2.button("Enviar alerta", icon=":material/send:", type="primary", key="ad-ac-enviar",
                         width="stretch", disabled=not alvos):
                u = st.session_state.get("usuario") or {}
                ok_n, falhas = 0, []
                with st.spinner(f"Enviando {len(alvos)} alerta(s)..."), emailer.sessao_smtp():
                    for a in alvos:
                        r = bases.loc[opc[a]]
                        ult = r["ult_dev"].strftime("%d/%m/%Y") if pd.notna(r["ult_dev"]) else ""
                        nome_op = f"{r['nome']} ({r['sigla']})" if r["nome"] != "—" else r["sigla"]
                        ok, msg = emailer.enviar_alerta_devolucao(
                            r["emails"][0], nome_op, r["sigla"], int(r["n_dev"]),
                            None if pd.isna(r["dias"]) else int(r["dias"]), ult,
                            {t_: int(r[t_]) for t_ in TIPOS}, destinatarios_adicionais=r["emails"][1:],
                            competencia=mes_rot, prazo=f"{prazo:%d/%m/%Y}", valor=float(r["valor"]))
                        if ok:
                            ok_n += 1
                            dados.registrar_alerta({
                                "data": dp.agora_sp().strftime("%Y-%m-%d %H:%M:%S"), "destino": r["sigla"],
                                "situacao": r["sit"], "dias_sem_devolver": "" if pd.isna(r["dias"]) else int(r["dias"]),
                                "pendente": int(r["pendente"]), "email": ", ".join(r["emails"]),
                                "enviado_por": u.get("nome", "")})
                        else:
                            falhas.append(f"{r['sigla']}: {msg}")
                if ok_n:
                    st.success(f"{ok_n} alerta(s) enviado(s).")
                for fa in falhas:
                    st.error(fa)

    # ---- Resumo para os GDL ----
    st.write("")
    with st.container(key="ad-box-ac-gdl"):
        gdls = [str(u.get("email", "")).strip() for u in dados.ler_usuarios()
                if str(u.get("perfil", "")).lower() == "gdl" and u.get("ativo") and str(u.get("email", "")).strip()]
        resumo = v[(v["sit"] != "Em dia") & (v["pendente"] > 0)]
        _md(f"<div class='ad-tit'>Enviar resumo de Leves sem devolução para os GDL<span>{len(gdls)} GDL com e-mail · "
            f"{_fmt(len(resumo))} base(s) sem devolver com pendência · {dp.fmt_brl(resumo['valor'].sum())}</span></div>")
        st.caption("Só as bases que não estão devolvendo (nunca devolveram ou estão há mais de 15 dias sem devolver). "
                   "Para o resumo com **todas as pendências** do mês, use o botão no fim da tela **Pendências**.")
        if not gdls:
            st.caption("Nenhum usuário GDL ativo com e-mail cadastrado (Bases e usuários).")
        elif resumo.empty:
            st.caption("Nenhuma base do filtro sem devolver com pendência neste mês.")
        elif st.button(f"Enviar Leves sem devolução de {mes_rot} para os GDL", icon=":material/forward_to_inbox:",
                       key="ad-ac-gdl"):
            linhas = [{"sigla": r["sigla"], "nome": r["nome"] if r["nome"] != "—" else "", "situacao": r["sit"],
                       "sem_devolver": "nunca devolveu" if r["n_dev"] == 0 else f"{int(r['dias'])} dias",
                       **{t_: int(r[t_]) for t_ in TIPOS}, "total": int(r["pendente"]), "valor": float(r["valor"])}
                      for _, r in resumo.sort_values("valor", ascending=False).iterrows()]
            with st.spinner("Enviando resumo..."):
                ok, msg = emailer.enviar_resumo_gdl(gdls, mes_rot, f"{prazo:%d/%m/%Y}", linhas)
            if ok:
                u = st.session_state.get("usuario") or {}
                dados.registrar_alerta({
                    "data": dp.agora_sp().strftime("%Y-%m-%d %H:%M:%S"), "destino": "RESUMO GDL",
                    "situacao": escolha, "dias_sem_devolver": "", "pendente": int(resumo["pendente"].sum()),
                    "email": ", ".join(gdls), "enviado_por": u.get("nome", "")})
                try:
                    dados.registrar_emails([{
                        "data": dp.agora_sp().strftime("%Y-%m-%d %H:%M:%S"), "tipo": "resumo_sem_devolucao_gdl",
                        "destino": "TODAS", "competencia": mes, "para": ", ".join(gdls), "cc": emailer.EMAIL_COPIA_FIXA,
                        "assunto": f"Leves sem devolução · {mes_rot}", "itens": int(resumo["pendente"].sum()),
                        "valor": round(float(resumo["valor"].sum()), 2), "enviado_por": u.get("nome", "")}])
                except Exception:  # noqa: BLE001
                    pass
                st.success(f"Resumo enviado para {len(gdls)} GDL ({len(linhas)} bases, {dp.fmt_brl(resumo['valor'].sum())}).")
            else:
                st.error(msg)


def _horas_uteis(ini: pd.Timestamp, fim: pd.Timestamp) -> float:
    """Horas entre dois momentos, sem contar sábados e domingos (prazo de 24h úteis)."""
    if pd.isna(ini) or pd.isna(fim) or fim <= ini:
        return 0.0
    total = 0.0
    dia = ini.normalize()
    while dia <= fim:
        if dia.weekday() < 5:
            a, b = max(ini, dia), min(fim, dia + pd.Timedelta(days=1))
            if b > a:
                total += (b - a).total_seconds() / 3600
        dia += pd.Timedelta(days=1)
    return total


def _fmt_horas(h: float) -> str:
    if h < 1:
        return f"{max(1, round(h * 60))} min"
    if h < 48:
        return f"{h:.1f} h".replace(".", ",")
    return f"{h / 24:.1f} dias".replace(".", ",")


def _limpar_filtros_ch() -> None:
    for k in ("ad-ch-busca", "ad-ch-periodo", "ad-ch-base", "ad-ch-sit", "ad-ch-tipo"):
        st.session_state.pop(k, None)


def _chamados() -> None:
    """Indicadores dos chamados: abertos, respondidos, aguardando e tempo de resposta."""
    _titulo_grande("Chamados", "Dúvidas abertas pelas bases no portal e o tempo de resposta do time.")
    df = pd.DataFrame(dados.ler_chamados())
    if df.empty:
        _md("<div class='dv-vazio'><b>Nenhum chamado registrado ainda.</b>"
            "<span>Os chamados abertos pelo portal aparecem aqui.</span></div>")
        return
    for c in ("respondido_em", "respondido_por", "anexos", "origem", "nova_msg_em"):
        if c not in df.columns:
            df[c] = ""
    # Contestação = chamado aberto pelo botão "Contestar valores" do e-mail de pendência.
    df["contest"] = df["origem"].astype(str).str.startswith("Contestação")
    df["contest_mes"] = df["origem"].astype(str).str.split("·", n=1).str[-1].str.strip().where(df["contest"], "")
    df["dt"] = pd.to_datetime(df["data"], errors="coerce")
    df["dt_resp"] = pd.to_datetime(df["respondido_em"], errors="coerce")
    df = df.dropna(subset=["dt"]).sort_values("dt", ascending=False)
    df["dia"] = df["dt"].dt.normalize()
    df["respondido"] = df["dt_resp"].notna()
    # Nova mensagem do Leve depois da resposta (gravada pelo script do Gmail): volta a aguardar.
    df["dt_nova"] = pd.to_datetime(df["nova_msg_em"], errors="coerce")
    df["nova_msg"] = df["respondido"] & df["dt_nova"].notna()
    df["aguardando"] = ~df["respondido"] | df["nova_msg"]
    df["horas"] = [_horas_uteis(a, b) if r else None for a, b, r in zip(df["dt"], df["dt_resp"], df["respondido"])]
    df["tem_anexo"] = df["anexos"].astype(str).str.strip().ne("") & ~df["anexos"].astype(str).str.strip().isin(["0", "Não", "nao"])
    hoje = dp.agora_sp().normalize()

    # ---- Filtros (movem os cards, o gráfico e a tabela) ----
    meses = sorted(df["dt"].dt.strftime("%Y-%m").unique(), reverse=True)
    opcoes = ["Todo o período", "Últimos 30 dias"] + [dp.rotulo_mes(m) for m in meses]
    bases = sorted([b for b in df["base"].unique() if b], key=str.lower)
    with st.container(key="ad-box-ch-filtros"):
        f = st.columns([1.1, 1.3, 1.1, 1.0, 1.6, 0.9], gap="small", vertical_alignment="bottom")
        periodo = f[0].selectbox("Período", opcoes, index=0, key="ad-ch-periodo")
        base_sel = f[1].multiselect("Base", bases, default=[], key="ad-ch-base", placeholder="Todas as bases")
        sit = f[2].selectbox("Situação", ["Todos", "Aguardando resposta", "Respondidos"], key="ad-ch-sit")
        tipo_ch = f[3].selectbox("Tipo", ["Todos", "Contestações", "Dúvidas"], key="ad-ch-tipo")
        busca = f[4].text_input("Buscar", placeholder="Número, operação ou mensagem", key="ad-ch-busca")
        with f[5]:
            st.button("Limpar filtros", icon=":material/filter_alt_off:", key="ad-ch-limpar",
                      on_click=_limpar_filtros_ch, width="stretch")
    v = df
    if periodo == "Últimos 30 dias":
        v = v[v["dia"] > hoje - pd.Timedelta(days=30)]
    elif periodo != "Todo o período":
        m = dict(zip([dp.rotulo_mes(x) for x in meses], meses))[periodo]
        v = v[v["dt"].dt.strftime("%Y-%m") == m]
    if base_sel:
        v = v[v["base"].isin(base_sel)]
    if tipo_ch == "Contestações":
        v = v[v["contest"]]
    elif tipo_ch == "Dúvidas":
        v = v[~v["contest"]]
    if busca:
        b = dp._normalizar(busca)
        alvo = (v["numero"] + " " + v["base"] + " " + v["nome"] + " " + v["mensagem"]).map(dp._normalizar)
        v = v[alvo.str.contains(b, regex=False)]
    v_cards = v  # os cards consideram período, base e busca; a situação filtra só a lista
    if sit == "Aguardando resposta":
        v = v[v["aguardando"]]
    elif sit == "Respondidos":
        v = v[~v["aguardando"]]

    # ---- Cards pequenos ----
    n = len(v_cards)
    resp = v_cards[v_cards["respondido"]]  # tempo de resposta: sempre a primeira resposta
    aguard = int(v_cards["aguardando"].sum())
    n_nova = int(v_cards["nova_msg"].sum())
    media = float(resp["horas"].mean()) if len(resp) else None
    no_prazo = 100 * float((resp["horas"] <= 24).mean()) if len(resp) else None
    pico = v_cards.groupby("dia").size()
    pico_txt = f"pico: {int(pico.max())} em {pico.idxmax():%d/%m}" if len(pico) else ""
    cards = [
        ("az", "Abertos", _fmt(n), (f"{_fmt(int(v_cards['contest'].sum()))} contestação(ões) · " if v_cards["contest"].any() else "") + pico_txt),
        ("vd", "Respondidos", _fmt(n - aguard), f"{100 * (n - aguard) / n:.0f}% do total".replace(".", ",") if n else ""),
        ("am" if aguard else "", "Aguardando resposta", _fmt(aguard),
         f"{_fmt(n_nova)} com nova mensagem do Leve" if n_nova else "sem resposta no e-mail"),
        ("", "Tempo médio de resposta", _fmt_horas(media) if media is not None else "—", "em horas úteis"),
        ("", "Respondidos em até 24h úteis", f"{no_prazo:.0f}%" if no_prazo is not None else "—", "prazo combinado com as bases"),
    ]
    _md("<div class='ch-cards'>" + "".join(
        f"<div class='ch-card {c}'><div class='l'>{_e(l)}</div><div class='v'>{val}</div><div class='s'>{_e(sub)}</div></div>"
        for c, l, val, sub in cards) + "</div>")

    # ---- Chamados por dia (compacto): respondidos e aguardando ----
    st.write("")
    with st.container(key="ad-box-ch-graf"):
        _md(f"<div class='ad-tit'>Chamados por dia<span>{_e(periodo)}</span></div>")
        if v_cards.empty:
            _md("<div class='ad-vazio'>Nenhum chamado para esse filtro.</div>")
        else:
            ini_g = v_cards["dia"].min()
            if periodo == "Últimos 30 dias":
                ini_g = hoje - pd.Timedelta(days=29)
            dias = pd.date_range(ini_g, max(v_cards["dia"].max(), hoje if periodo == "Últimos 30 dias" else v_cards["dia"].max()))
            r_dia = v_cards[~v_cards["aguardando"]].groupby("dia").size().reindex(dias, fill_value=0)
            a_dia = v_cards[v_cards["aguardando"]].groupby("dia").size().reindex(dias, fill_value=0)
            fig = go.Figure()
            fig.add_trace(go.Bar(x=dias, y=r_dia.values, name="Respondidos", marker=dict(color="#006aff", line=dict(width=0)),
                                 hovertemplate="%{x|%d/%m}: %{y} respondido(s)<extra></extra>"))
            fig.add_trace(go.Bar(x=dias, y=a_dia.values, name="Aguardando", marker=dict(color="#f5b544", line=dict(width=0)),
                                 hovertemplate="%{x|%d/%m}: %{y} aguardando<extra></extra>"))
            fig = _layout_plotly(fig, 170)
            fig.update_layout(barmode="stack", bargap=0.25, margin=dict(l=4, r=4, t=26, b=4),
                              font=dict(family="Montserrat, sans-serif", size=11, color="#5b6b82"),
                              legend=dict(orientation="h", y=1.25, x=1, xanchor="right", traceorder="normal",
                                          font=dict(family="Montserrat, sans-serif", size=11, color="#14213d")),
                              hovermode="x unified")
            fig.update_xaxes(tickformat="%d/%m", showgrid=False, showline=False, zeroline=False, ticks="",
                             tickfont=dict(family="Montserrat, sans-serif", size=10, color="#8a96aa"))
            fig.update_yaxes(visible=False, showgrid=False, zeroline=False, rangemode="tozero")
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

    # ---- Tabela ----
    st.write("")
    with st.container(key="ad-box-ch-lista"):
        _md(f"<div class='ad-tit'>Chamados<span>{_fmt(len(v))} no filtro · mais recentes primeiro</span></div>")
        if v.empty:
            _md("<div class='ad-vazio'>Nenhum chamado para esse filtro.</div>")
        else:
            def linha(r) -> str:
                if r["nova_msg"]:
                    resp_html = (f"<span class='ch-sel nova' title='Respondido em {r['dt_resp']:%d/%m/%Y %H:%M}. "
                                 f"O Leve escreveu de novo em {r['dt_nova']:%d/%m/%Y %H:%M}'>Nova msg</span>")
                    tempo = _fmt_horas(r["horas"])
                elif r["respondido"]:
                    resp_html = (f"<span class='ch-sel sim' title='Respondido em {r['dt_resp']:%d/%m/%Y %H:%M}"
                                 f"{' por ' + _e(r['respondido_por']) if r['respondido_por'] else ''}'>Sim</span>")
                    tempo = _fmt_horas(r["horas"])
                else:
                    resp_html, tempo = "<span class='ch-sel nao'>Não</span>", "—"
                anexo = "<span class='ch-sel anx'>Anexo</span>" if r["tem_anexo"] else "—"
                return (f"<tr><td class='n'>{_e(r['numero'])}</td><td class='d'>{r['dt']:%d/%m/%Y %H:%M}</td>"
                        f"<td>{'<span class=ad-mes>' + _e(r['base']) + '</span>' if r['base'] else '—'}</td>"
                        f"<td class='o' title='{_e1(r['nome'])}'>{_e1(r['nome'])}</td>"
                        f"<td class='m' title='{_e1(r['mensagem'])}'>"
                        + (f"<span class='ch-sel nao' style='margin-right:6px'>Contestação · {_e(r['contest_mes'])}</span>"
                           if r["contest"] else "")
                        + f"{_e1(r['mensagem'])}</td>"
                        f"<td class='c'>{anexo}</td><td class='c'>{resp_html}</td><td class='c d'>{tempo}</td></tr>")
            _md("<table class='ch-t'><colgroup><col style='width:100px'><col style='width:132px'><col style='width:74px'>"
                "<col style='width:22%'><col><col style='width:82px'><col style='width:118px'><col style='width:92px'></colgroup>"
                "<thead><tr><th>Chamado</th><th>Aberto em</th><th>Base</th><th>Operação</th><th>Mensagem</th>"
                "<th class='c'>Anexo</th><th class='c'>Respondido</th><th class='c'>Tempo</th></tr></thead><tbody>"
                + "".join(linha(r) for _, r in v.head(150).iterrows()) + "</tbody></table>")
            if len(v) > 150:
                st.caption(f"Mostrando os 150 mais recentes de {_fmt(len(v))}. Use os filtros ou exporte o Excel para ver todos.")

        # marcar à mão quando a resposta não foi pelo e-mail (ou o script ainda não passou)
        pend = df[df["aguardando"]]
        if not pend.empty:
            c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
            escolha = c1.selectbox("Marcar como respondido",
                                   pend["numero"] + " · " + pend["nome"] + pend["nova_msg"].map({True: " · nova mensagem do Leve", False: ""}),
                                   index=None, placeholder="Escolha um chamado aguardando resposta", key="ad-ch-marcar")
            if c2.button("Marcar respondido", icon=":material/check:", key="ad-ch-marcar-btn", width="stretch",
                         disabled=not escolha):
                u = st.session_state.get("usuario") or {}
                ok = dados.marcar_chamado_respondido(escolha.split(" · ")[0], dp.agora_sp().strftime("%Y-%m-%d %H:%M:%S"),
                                                     u.get("nome", "") + " (portal)")
                (st.toast if ok else st.warning)(f"{escolha.split(' · ')[0]} marcado como respondido." if ok
                                                  else "Esse chamado já estava respondido.")
                st.rerun()

        exp = v.assign(**{"Aberto em": v["dt"].dt.strftime("%d/%m/%Y %H:%M"),
                          "Tipo": ["Contestação · " + m if c else "Dúvida" for c, m in zip(v["contest"], v["contest_mes"])],
                          "Anexo": v["tem_anexo"].map({True: "Sim", False: "Não"}),
                          "Respondido": [("Nova mensagem do Leve" if nm else "Sim") if r else "Não"
                                         for r, nm in zip(v["respondido"], v["nova_msg"])],
                          "Nova mensagem do Leve em": v["dt_nova"].where(v["nova_msg"]).dt.strftime("%d/%m/%Y %H:%M").fillna(""),
                          "Respondido em": v["dt_resp"].dt.strftime("%d/%m/%Y %H:%M").fillna(""),
                          "Tempo de resposta (h úteis)": v["horas"].map(lambda h: round(h, 1) if h is not None and h == h else "")})[
            ["numero", "Aberto em", "Tipo", "base", "nome", "email", "mensagem", "Anexo", "Respondido", "Respondido em",
             "Tempo de resposta (h úteis)", "Nova mensagem do Leve em"]].rename(
            columns={"numero": "Chamado", "base": "Base", "nome": "Operação", "email": "E-mail", "mensagem": "Mensagem"})
        por_dia = (v_cards.groupby("dia").agg(Abertos=("numero", "count"), Respondidos=("respondido", "sum"))
                   .reset_index().sort_values("dia"))
        por_dia["Dia"] = por_dia["dia"].dt.strftime("%d/%m/%Y")
        por_dia = por_dia[["Dia", "Abertos", "Respondidos"]]
        st.download_button("Exportar Excel", _excel_pendencias(por_dia, exp, f"Chamados — {periodo}", ("Por dia", "Chamados")),
                           file_name="chamados.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           icon=":material/download:", key="ad-ch-xlsx")


def _limpar_filtros_cob() -> None:
    for k in ("ad-cb-mes", "ad-cb-op"):
        st.session_state.pop(k, None)


def _conciliacao_cobrancas() -> None:
    """Notas de crédito dos insumos não devolvidos (aba Cobrancas da LEVES APP)."""
    _titulo_grande("Cobranças",
                   "Insumos não devolvidos cobrados das bases: uma nota por base, por mês.")
    minha = _minha_base()
    notas = _da_minha_base(dp.notas_credito())
    if notas.empty:
        if minha is not None:
            _md("<div class='dv-vazio'><b>Nenhuma nota de débito para a sua base.</b>"
                "<span>Quando houver cobrança por insumos não devolvidos no prazo, a nota aparece aqui.</span></div>")
        else:
            _md("<div class='dv-vazio'><b>Nenhuma nota de crédito lançada ainda.</b>"
                "<span>As notas lançadas na aba Cobrancas da planilha LEVES APP aparecem aqui.</span></div>")
        return

    meses = sorted([m for m in notas["mes"].unique() if m], reverse=True)
    rot = {dp.rotulo_mes(m): m for m in meses}
    with st.container(key="ad-box-cb-filtros"):
        f = st.columns([1.4, 2, 0.9] if minha is None else [2, 1.4, 0.9], gap="small", vertical_alignment="bottom")
        mes_sel = f[0].multiselect("Competência", list(rot), default=[], key="ad-cb-mes", placeholder="Todas as competências")
        op_sel = []
        if minha is None:
            ops = sorted([d for d in notas["destino"].unique() if d], key=str.lower)
            op_sel = f[1].multiselect("Operação", ops, default=[], key="ad-cb-op", placeholder="Todas as operações")
        with f[2]:
            st.button("Limpar filtros", icon=":material/filter_alt_off:", key="ad-cb-limpar",
                      on_click=_limpar_filtros_cob, width="stretch")

    v = notas
    if mes_sel:
        v = v[v["mes"].isin([rot[m] for m in mes_sel])]
    if op_sel:
        v = v[v["destino"].isin(op_sel)]

    sem_base = v[v["destino"] == ""]
    if not sem_base.empty:
        _md(f"<div class='pd-faixa amarelo'>{len(sem_base)} nota(s) sem base preenchida na planilha: "
            f"{_e(', '.join(sem_base['nota']))}.</div>")

    total = float(v["valor"].sum())
    n_notas = len(v)
    n_bases = v.loc[v["destino"] != "", "destino"].nunique()
    medio = total / n_notas if n_notas else 0
    cards = [
        (dp.fmt_brl(total), "VALOR TOTAL REGISTRADO", f"{len(set(v['mes']))} competência(s)"),
        (_fmt(n_notas), "NOTAS DE DÉBITO", "uma por base, por mês"),
        (_fmt(n_bases), "OPERAÇÕES", "com pelo menos uma nota"),
    ]
    if minha is not None:
        cards[1] = (_fmt(n_notas), "NOTAS DE DÉBITO", "uma por mês cobrado")
        cards[2] = (dp.fmt_brl(medio), "VALOR MÉDIO POR NOTA", "por competência cobrada")
    st.write("")
    k = st.columns(3, gap="medium")
    for col, (valor_c, rotulo, sub) in zip(k, cards):
        col.markdown(f"<div class='ad-big'><div class='v pd-v'>{valor_c}</div>"
                     f"<div class='l'>{_e(rotulo)}</div><div class='s'>{_e(sub)}</div></div>", unsafe_allow_html=True)

    # ---- ranking de bases e evolução por competência ----
    st.write("")
    g1, g2 = st.columns([1.15, 1], gap="medium") if minha is None else (st.empty(), st.container())
    por_base = v[v["destino"] != ""].groupby("destino").agg(valor=("valor", "sum"), notas=("nota", "count")) \
                .sort_values("valor", ascending=False)
    if minha is None:
      with g1, st.container(key="ad-box-cb-top"):
        _md("<div class='ad-tit'>Bases com maior valor cobrado<span>top 5 · % do total</span></div>")
        top = por_base.head(5)
        if top.empty:
            _md("<div class='ad-vazio'>Sem notas para os filtros escolhidos.</div>")
        else:
            maior = float(top["valor"].max()) or 1.0
            _md("<div class='rk-lista'>" + "".join(
                f"<div class='rk'><div class='rk-n'>{i}</div><div class='rk-c'>"
                f"<div class='rk-l'><b>{_e(d)}</b><span>{_fmt(r['notas'])} nota(s) · {100 * r['valor'] / (total or 1):.1f}% do total</span>"
                f"<em>{dp.fmt_brl(r['valor'])}</em></div>"
                f"<div class='rk-b'><span style='width:{100 * r['valor'] / maior:.0f}%'></span></div></div></div>"
                for i, (d, r) in enumerate(top.iterrows(), start=1)) + "</div>")
    with g2, st.container(key="ad-box-cb-mes"):
        _md("<div class='ad-tit'>Por competência<span>valor e quantidade de notas</span></div>")
        pm = v.groupby("mes").agg(valor=("valor", "sum"), notas=("nota", "count")).sort_index(ascending=False)
        maior_m = float(pm["valor"].max()) if not pm.empty else 1.0
        _md("".join(
            f"<div class='pd-ins'><div class='pd-ins-top'><b>{_e(dp.rotulo_mes(m) if m else '—')}</b><span>{dp.fmt_brl(r['valor'])}</span></div>"
            f"<div class='pd-barra'><span style='width:{100 * r['valor'] / (maior_m or 1):.0f}%'></span></div>"
            f"<div class='pd-ins-sub'>{_fmt(r['notas'])} nota(s) emitida(s)</div></div>"
            for m, r in pm.iterrows()))

    # ---- tabela de notas ----
    st.write("")
    with st.container(key="ad-box-cb-tab"):
        _md(f"<div class='ad-tit'>Notas de débito<span>{_fmt(n_notas)} nota(s) · maiores valores primeiro</span></div>")
        t = v.sort_values(["mes", "valor"], ascending=[False, False])
        linhas = []
        for _, r in t.iterrows():
            data_txt = r["dt"].strftime("%d/%m/%Y") if pd.notna(r["dt"]) else "—"
            base_txt = f"<b>{_e(r['destino'])}</b>" if r["destino"] else "<span class='ad-pill vermelho'>Sem base</span>"
            linhas.append(f"<tr><td>{_e(r['nota'])}</td><td><span class='ad-mes'>{_e(r['rotulo'])}</span></td>"
                          f"<td>{_e(data_txt)}</td><td>{base_txt}</td><td class='b'>{dp.fmt_brl(r['valor'])}</td>"
                          f"<td>{_e(r['emitida_por'] or '—')}</td></tr>")
        rod = (f"<tr class='tot'><td>Total</td><td></td><td></td><td>{_fmt(n_bases)} base(s)</td>"
               f"<td>{dp.fmt_brl(total)}</td><td></td></tr>")
        _md("<div class='ad-grade'><table class='ad-t2 cb-t'><thead><tr><th>Nota</th><th>Competência</th><th>Emissão</th>"
            "<th>Base</th><th>Valor</th><th>Emitida por</th></tr></thead><tbody>" + "".join(linhas) + rod + "</tbody></table></div>")
        exp = t.assign(Emissão=t["dt"].dt.strftime("%d/%m/%Y"))[["nota", "rotulo", "Emissão", "destino", "valor", "emitida_por"]] \
               .rename(columns={"nota": "Nota", "rotulo": "Competência", "destino": "Base", "valor": "Valor (R$)",
                                "emitida_por": "Emitida por"})
        st.download_button("Exportar Excel", _excel_pendencias(exp, por_base.reset_index().rename(
                               columns={"destino": "Base", "valor": "Valor (R$)", "notas": "Notas"}), "Cobranças"),
                           file_name="cobrancas.xlsx",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           icon=":material/download:", key="ad-cb-xlsx")


def _acompanhamento_cobranca(mes: str) -> tuple[dict, dict]:
    """Por base (sigla normalizada) na competência `mes`:
    - último e-mail de pendência enviado ("02/12 10:48");
    - contestação mais recente aberta pelo botão do e-mail (número, respondida, mensagem).
    """
    ult, cont = {}, {}
    try:
        em = pd.DataFrame(dados.ler_emails())
        if not em.empty:
            em = em[(em["tipo"] == "pendencia") & (em["competencia"] == mes)].copy()
            em["dt"] = pd.to_datetime(em["data"], errors="coerce")
            for d, g in em.dropna(subset=["dt"]).groupby(em["destino"].map(dp._normalizar)):
                ult[d] = f"{g['dt'].max():%d/%m %H:%M}"
    except Exception:  # noqa: BLE001 — sem a aba ainda, a tela segue sem a coluna preenchida
        pass
    try:
        ch = pd.DataFrame(dados.ler_chamados())
        if not ch.empty and "origem" in ch.columns:
            rot = dp.rotulo_mes(mes)
            ch = ch[ch["origem"].astype(str).str.startswith("Contestação") & ch["origem"].astype(str).str.contains(rot, regex=False)].copy()
            ch["dt"] = pd.to_datetime(ch["data"], errors="coerce")
            for d, g in ch.sort_values("dt").groupby(ch["base"].map(dp._normalizar)):
                r = g.iloc[-1]
                cont[d] = {"numero": r["numero"], "mensagem": str(r.get("mensagem", ""))[:300],
                           "respondido": bool(str(r.get("respondido_em", "") or "").strip())
                                         and not str(r.get("nova_msg_em", "") or "").strip()}
    except Exception:  # noqa: BLE001
        pass
    return ult, cont


def _limpar_filtros_pend() -> None:
    for k in ("ad-pd-comp", "ad-pd-op", "ad-pd-ins", "ad-pd-so-sacas"):
        st.session_state.pop(k, None)


def _nomes_operacao() -> dict:
    """Sigla normalizada -> nome da operação (cadastro de usuários de operação)."""
    nomes = {}
    for u in dados.ler_usuarios():
        if str(u.get("perfil", "")).lower() in ("admin", "gdl", "recebimento"):
            continue
        sig = dp._normalizar(u.get("destino", ""))
        if sig and sig != "*" and (sig not in nomes or u.get("ativo")):
            nomes[sig] = str(u.get("nome", "")).strip()
    return nomes


def _col_pend(df: pd.DataFrame) -> str:
    """Coluna de pendente da tela: pelo recebimento no CD quando disponível."""
    return "pend" if "pend" in df.columns else "cobravel"


def _so_sacas_por_base(mes: str, pr: dict, destinos: list[str] | None = None) -> pd.DataFrame:
    """G/P lançados pelo sistema para as bases "só sacas" no mês (não cobrados no portal)."""
    raw = dp.envios_so_sacas_sistema(mes)
    if destinos:
        raw = raw[raw["destino"].astype(str).isin(destinos)]
    if raw.empty:
        return pd.DataFrame(columns=["GAYLORD", "PALLET", "valor"])
    t = (raw.pivot_table(index="destino", columns="tipo", values="total", aggfunc="sum", fill_value=0)
            .reindex(columns=["GAYLORD", "PALLET"], fill_value=0).astype(int))
    t["valor"] = sum(t[c] * float(pr.get(c, 0) or 0) for c in ("GAYLORD", "PALLET"))
    return t.sort_values("valor", ascending=False)


def _excel_pendencias_insumos(v: pd.DataFrame, tipos: list[str], titulo: str, subtitulo: str,
                              so_sacas: pd.DataFrame | None = None, rot_mes: str = "") -> bytes:
    """Pendências por base, insumo a insumo: enviado × devolvido × pendente.

    Montserrat, tudo centralizado, cabeçalho agrupado por insumo e linha de total.
    """
    import io

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    nomes = _nomes_operacao()
    linhas = []
    for dest, g in v.groupby("destino"):
        if int(g[_col_pend(g)].sum()) <= 0:  # só bases com pendência
            continue
        lin = {"sigla": str(dest), "operacao": nomes.get(dp._normalizar(dest), "") or "—"}
        for t in tipos:
            gt = g[g["tipo"] == t]
            lin[(t, "env")] = int(gt["enviado"].sum())
            lin[(t, "dev")] = int(gt["devolvido"].sum())
            lin[(t, "pen")] = int(gt[_col_pend(g)].sum())
        lin["env"] = int(g["enviado"].sum())
        lin["dev"] = int(g["devolvido"].sum())
        lin["pen"] = int(g[_col_pend(g)].sum())
        lin["valor"] = float(g["valor"].sum())
        linhas.append(lin)
    linhas.sort(key=lambda x: (-x["valor"], -x["pen"]))

    F = "Montserrat"
    azul, azul_claro, azul_bg = "006AFF", "EAF3FF", "F5F9FF"
    texto, cinza = "14213D", "66728A"
    meio = Alignment(horizontal="center", vertical="center", wrap_text=True)
    fino = Side(style="thin", color="E3E9F2")
    borda = Border(bottom=fino)

    wb = Workbook()
    ws = wb.active
    ws.title = "Pendências"
    ws.sheet_view.showGridLines = False

    grupos = [(NOME[t].upper(), t) for t in tipos] + [("TOTAL", None)]
    n_cols = 2 + 3 * len(grupos) + 1
    ult = get_column_letter(n_cols)

    ws.merge_cells(f"A1:{ult}1")
    ws["A1"] = titulo
    ws["A1"].font = Font(name=F, bold=True, size=15, color=texto)
    ws.merge_cells(f"A2:{ult}2")
    ws["A2"] = subtitulo
    ws["A2"].font = Font(name=F, size=10, color=cinza)
    for cel in ("A1", "A2"):
        ws[cel].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 26

    # cabeçalho agrupado (linhas 4 e 5)
    cab_cor = PatternFill("solid", fgColor=azul)
    sub_cor = PatternFill("solid", fgColor=azul_claro)
    for col, rot in ((1, "Sigla"), (2, "Operação"), (n_cols, "Valor pendente (R$)")):
        ws.merge_cells(start_row=4, start_column=col, end_row=5, end_column=col)
        c = ws.cell(row=4, column=col, value=rot)
        c.font = Font(name=F, bold=True, color="FFFFFF")
        c.fill = cab_cor
        c.alignment = meio
        ws.cell(row=5, column=col).fill = cab_cor
    for i, (rot, _) in enumerate(grupos):
        c0 = 3 + 3 * i
        ws.merge_cells(start_row=4, start_column=c0, end_row=4, end_column=c0 + 2)
        c = ws.cell(row=4, column=c0, value=rot)
        c.font = Font(name=F, bold=True, color="FFFFFF")
        c.fill = cab_cor
        c.alignment = meio
        for j, sub in enumerate(["Enviado", "Devolvido", "Pendente"]):
            cs = ws.cell(row=5, column=c0 + j, value=sub)
            cs.font = Font(name=F, bold=True, size=9.5, color=("B42318" if sub == "Pendente" else texto))
            cs.fill = sub_cor
            cs.alignment = meio
            ws.cell(row=4, column=c0 + j).fill = cab_cor
    ws.row_dimensions[4].height = 22
    ws.row_dimensions[5].height = 20

    def escrever(r: int, lin: dict, total: bool = False):
        vals = [lin["sigla"], lin["operacao"]]
        for _, t in grupos:
            if t is None:
                vals += [lin["env"], lin["dev"], lin["pen"]]
            else:
                vals += [lin[(t, "env")], lin[(t, "dev")], lin[(t, "pen")]]
        vals.append(lin["valor"])
        for ci, val in enumerate(vals, start=1):
            c = ws.cell(row=r, column=ci, value=val)
            eh_pend = ci > 2 and ci < n_cols and (ci - 3) % 3 == 2
            c.font = Font(name=F, bold=total or ci == 1 or eh_pend,
                          color=("B42318" if eh_pend else (azul if ci == 1 and not total else texto)))
            c.alignment = meio
            c.border = borda
            if ci > 2:
                c.number_format = '"R$" #,##0.00' if ci == n_cols else "#,##0"
            if total:
                c.fill = PatternFill("solid", fgColor=azul_claro)
            elif r % 2 == 0:
                c.fill = PatternFill("solid", fgColor=azul_bg)

    r = 6
    for lin in linhas:
        escrever(r, lin)
        r += 1
    if linhas:
        tot = {"sigla": "TOTAL", "operacao": f"{len(linhas)} base(s)"}
        for k in [k for k in linhas[0] if k not in ("sigla", "operacao")]:
            tot[k] = sum(x[k] for x in linhas)
        escrever(r, tot, total=True)
        ws.row_dimensions[r].height = 22

    larguras = [10, 42] + [12] * (3 * len(grupos)) + [20]
    for i, w in enumerate(larguras, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "C6"

    # Aba de auditoria: G/P que o sistema lançou para as bases "só sacas" (não cobrados).
    if so_sacas is not None and not so_sacas.empty:
        w2 = wb.create_sheet("Só sacas · sistema")
        w2.sheet_view.showGridLines = False
        w2.merge_cells("A1:F1")
        w2["A1"] = f"Gaylords e pallets no sistema · não cobrados · {rot_mes}"
        w2["A1"].font = Font(name=F, bold=True, size=14, color=texto)
        w2.merge_cells("A2:F2")
        w2["A2"] = ("Bases que recebem só sacas (aba Auditoria G/P). Número real da aba Envios; "
                    "o portal não cobra esses itens.")
        w2["A2"].font = Font(name=F, size=10, color=cinza)
        cab2 = ["Sigla", "Operação", "Gaylords", "Pallets", "Total", "Valor não cobrado (R$)"]
        for ci, rot in enumerate(cab2, start=1):
            c = w2.cell(row=4, column=ci, value=rot)
            c.font = Font(name=F, bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor=azul)
            c.alignment = meio
        r2 = 5
        for dest, row in so_sacas.iterrows():
            vals = [str(dest), nomes.get(dp._normalizar(dest), "") or "—", int(row["GAYLORD"]), int(row["PALLET"]),
                    int(row["GAYLORD"] + row["PALLET"]), float(row["valor"])]
            for ci, val in enumerate(vals, start=1):
                c = w2.cell(row=r2, column=ci, value=val)
                c.font = Font(name=F, bold=ci == 1, color=azul if ci == 1 else texto)
                c.alignment = meio
                c.border = borda
                if ci > 2:
                    c.number_format = '"R$" #,##0.00' if ci == 6 else "#,##0"
            r2 += 1
        tots = ["TOTAL", f"{len(so_sacas)} base(s)", int(so_sacas["GAYLORD"].sum()), int(so_sacas["PALLET"].sum()),
                int(so_sacas["GAYLORD"].sum() + so_sacas["PALLET"].sum()), float(so_sacas["valor"].sum())]
        for ci, val in enumerate(tots, start=1):
            c = w2.cell(row=r2, column=ci, value=val)
            c.font = Font(name=F, bold=True, color=texto)
            c.fill = PatternFill("solid", fgColor=azul_claro)
            c.alignment = meio
            if ci > 2:
                c.number_format = '"R$" #,##0.00' if ci == 6 else "#,##0"
        for i, wd in enumerate([10, 42, 12, 12, 12, 24], start=1):
            w2.column_dimensions[get_column_letter(i)].width = wd

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _estilo_montserrat(ws) -> None:
    """Montserrat e conteúdo centralizado em todas as células da aba."""
    from copy import copy

    from openpyxl.styles import Alignment

    for row in ws.iter_rows():
        for c in row:
            f = copy(c.font)
            f.name = "Montserrat"
            c.font = f
            c.alignment = Alignment(horizontal="center", vertical="center")


def _excel_pendencias(por_base: pd.DataFrame, detalhe: pd.DataFrame, titulo: str,
                      abas: tuple[str, str] = ("Por base", "Base x insumo")) -> bytes:
    import io

    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for nome, df in ((abas[0], por_base), (abas[1], detalhe)):
            df.to_excel(w, index=False, sheet_name=nome, startrow=1)
            ws = w.sheets[nome]
            ws["A1"] = titulo
            ws["A1"].font = Font(bold=True, size=12, color="14213D")
            for c in ws[2]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="006AFF")
            for i, col in enumerate(df.columns, start=1):
                ws.column_dimensions[get_column_letter(i)].width = max(12, len(str(col)) + 4)
            _estilo_montserrat(ws)
    return buf.getvalue()


def _pendencias() -> None:
    """Conciliação + pendências num módulo só (mesma base: dp.conciliacao)."""
    import emailer

    minha = _minha_base()
    _titulo_grande("Pendências de devolução",
                   "Enviado × devolvido por competência e o valor que ainda falta devolver."
                   if minha is not None else
                   "Enviado × devolvido por competência, valor pendente e cobrança das bases.")
    env = _da_minha_base(dp.envios_df())
    if env.empty:
        st.info("Nenhum envio registrado ainda.")
        return
    meses = sorted(env["mes"].unique(), reverse=True)
    rot_mes = {dp.rotulo_mes(m): m for m in meses}
    pr = dp.precos()

    # ---- Filtros ----
    with st.container(key="ad-box-pd-filtros"):
        f = (st.columns([1.1, 1.4, 0.9], gap="small", vertical_alignment="bottom") if minha is not None
             else st.columns([1.1, 1.8, 1.4, 0.9], gap="small", vertical_alignment="bottom"))
        comp_rot = f[0].selectbox("Competência", list(rot_mes), index=0, key="ad-pd-comp")
        mes = rot_mes[comp_rot]
        base = dp.conciliacao(mes)
        if base.empty:
            st.info(f"Sem envios em {comp_rot}.")
            return
        base = _da_minha_base(base[base["tipo"].isin(TIPOS)]).copy()
        op_sel = []
        if minha is None:
            ops = sorted(base["destino"].astype(str).unique(), key=str.lower)
            op_sel = f[1].multiselect("Operação", ops, default=[], key="ad-pd-op", placeholder="Todas as operações")
        ins_sel = f[-2].multiselect("Insumo", [NOME[t].upper() for t in TIPOS], default=[], key="ad-pd-ins",
                                    placeholder="Todos os insumos")
        with f[-1]:
            st.button("Limpar filtros", icon=":material/filter_alt_off:", key="ad-pd-limpar",
                      on_click=_limpar_filtros_pend, width="stretch")
        so_sacas = dp.bases_so_sacas()
        so_sacas_f = False
        if minha is None and so_sacas:
            so_sacas_f = st.toggle(f"Só as bases que recebem só sacas ({len(so_sacas)})", key="ad-pd-so-sacas",
                                   help="Bases da aba Auditoria G/P da planilha.")

    # Pendente da tela = enviado − RECEBIDO no CD (só baixa quando o recebimento
    # é confirmado). O que o Leve registrou e ainda não chegou fica "em trânsito".
    # E-mail às bases e fechamento da cobrança continuam usando "cobravel".
    preco_tipo = base["tipo"].map(lambda t: float(pr.get(t, 0) or 0))
    base["pend"] = base["pendente_receb"] if "pendente_receb" in base else base["cobravel"]
    base["transito"] = base["em_transito"] if "em_transito" in base else 0
    base["valor"] = base["pend"] * preco_tipo
    base["valor_transito"] = base["transito"] * preco_tipo
    base["valor_cobravel"] = base["cobravel"] * preco_tipo
    v = base
    if op_sel:
        v = v[v["destino"].astype(str).isin(op_sel)]
    if so_sacas_f:
        v = v[v["destino"].map(dp._normalizar).isin(so_sacas)]
    tipos = [t for t in TIPOS if NOME[t].upper() in ins_sel] or TIPOS
    v = v[v["tipo"].isin(tipos)]

    # ---- Situação da competência ----
    prazo = dp.prazo_devolucao(mes)
    fechada = dados.competencia_ja_fechada(mes)
    fechavel = dp.competencia_fechavel(mes)
    if fechada:
        faixa = ("verde", f"Competência fechada — os itens cobrados de {comp_rot} já receberam baixa.")
    elif fechavel:
        faixa = ("amarelo", f"Prazo encerrado em {prazo:%d/%m/%Y} — o pendente já pode ser cobrado"
                            + (" (fechamento no fim da tela)." if _eh_admin() else "."))
    else:
        ini = dp.agora_sp().normalize() + pd.Timedelta(days=1)
        dias = int(sum(1 for d in pd.date_range(ini, prazo.normalize()) if d.weekday() < 5)) if prazo.normalize() >= ini else 0
        faixa = ("azul", f"Devoluções de {comp_rot} aceitas até {prazo:%d/%m/%Y} — "
                         + ("falta 1 dia útil." if dias == 1 else f"faltam {dias} dias úteis."))
    _md(f"<div class='pd-faixa {faixa[0]}'>{_e(faixa[1])}</div>")
    if minha is not None and len(dp.tipos_da_base(minha, mes)) < len(TIPOS):
        _md(_SELO_SO_SACAS_HTML)

    # ---- Cards ----
    pend_itens = int(v["pend"].sum())
    valor = float(v["valor"].sum())
    valor_transito = float(v["valor_transito"].sum())
    itens_transito = int(v["transito"].sum())
    enviado = int(v["enviado"].sum())
    recebido = int(v["devolvido"].sum())
    taxa = 100 * recebido / enviado if enviado else 0
    bases_pend = v.loc[v["pend"] > 0, "destino"].nunique()
    bases_tot = v["destino"].nunique()
    por_tipo = v.groupby("tipo")["pend"].sum()
    detalhe_tipo = " · ".join(f"{_fmt(por_tipo.get(t, 0))} {NOME[t].lower()}" for t in tipos)
    sub_valor = (f"inclui {dp.fmt_brl(valor_transito)} em trânsito ({_fmt(itens_transito)} itens)"
                 if itens_transito else "não recebidos no CD × preço")
    cards = [
        (dp.fmt_brl(valor), "VALOR PENDENTE", sub_valor),
        (_fmt(pend_itens), "INSUMOS PENDENTES", detalhe_tipo),
        (f"{_fmt(bases_pend)}", "BASES COM PENDÊNCIA", f"de {_fmt(bases_tot)} bases com envio")
        if minha is None else
        (f"{_fmt(enviado)}", "INSUMOS RECEBIDOS", f"enviados pela Loggi em {comp_rot}"),
        (f"{taxa:.1f}%".replace(".", ","), "TAXA DE DEVOLUÇÃO", f"{_fmt(recebido)} recebidos de {_fmt(enviado)} enviados"),
    ]
    st.write("")
    k = st.columns(4, gap="medium")
    for i, (col, (valor_c, rotulo, sub)) in enumerate(zip(k, cards)):
        col.markdown(f"<div class='ad-big pd-card{' pd-card-destaque' if i == 0 else ''}'><div class='v pd-v'>{valor_c}</div>"
                     f"<div class='l'>{_e(rotulo)}</div><div class='s'>{_e(sub)}</div></div>", unsafe_allow_html=True)

    # ---- Por base ----
    piv_q = v.pivot_table(index="destino", columns="tipo", values="pend", aggfunc="sum", fill_value=0).reindex(columns=tipos, fill_value=0)
    agg = v.groupby("destino").agg(enviado=("enviado", "sum"), recebido=("devolvido", "sum"),
                                   pendente=("pend", "sum"), transito=("transito", "sum"),
                                   valor=("valor", "sum"))
    por_base = agg.join(piv_q)
    por_base["taxa"] = (100 * por_base["recebido"] / por_base["enviado"]).where(por_base["enviado"] > 0, 0)
    por_base = por_base[por_base["pendente"] > 0]  # só bases com pendência
    por_base = por_base.sort_values(["valor", "pendente"], ascending=False)
    emails = {d: dp.emails_por_destino(d) for d in por_base.index}
    ult_email, contest = _acompanhamento_cobranca(mes)

    st.write("")
    g1, g2 = st.columns([1.15, 1], gap="medium") if minha is None else (st.empty(), st.container())
    if minha is None:
      with g1, st.container(key="ad-box-pd-top"):
        _md("<div class='ad-tit'>Bases com maior valor pendente<span>top 5 · % do total pendente</span></div>")
        top = por_base[por_base["valor"] > 0].head(5)
        if top.empty:
            _md("<div class='ad-vazio'>Nenhuma pendência para os filtros escolhidos.</div>")
        else:
            total_val = float(por_base["valor"].sum()) or 1.0
            maior = float(top["valor"].max()) or 1.0
            itens = "".join(
                f"<div class='rk'><div class='rk-n'>{i}</div><div class='rk-c'>"
                f"<div class='rk-l'><b>{_e(d)}</b><span>{_fmt(r['pendente'])} itens · {100 * r['valor'] / total_val:.1f}% do total</span>"
                f"<em>{dp.fmt_brl(r['valor'])}</em></div>"
                f"<div class='rk-b'><span style='width:{100 * r['valor'] / maior:.0f}%'></span></div></div></div>"
                for i, (d, r) in enumerate(top.iterrows(), start=1))
            _md(f"<div class='rk-lista'>{itens}</div>")
    with g2, st.container(key="ad-box-pd-ins"):
        _md("<div class='ad-tit'>Pendente por insumo<span>quantidade e valor</span></div>")
        linhas = ""
        for t in tipos:
            q = int(v.loc[v["tipo"] == t, "pend"].sum())
            val = float(v.loc[v["tipo"] == t, "valor"].sum())
            env_t = int(v.loc[v["tipo"] == t, "enviado"].sum())
            pct = 100 * q / env_t if env_t else 0
            linhas += (f"<div class='pd-ins'><div class='pd-ins-top'><b>{NOME[t].upper()}</b><span>{dp.fmt_brl(val)}</span></div>"
                       f"<div class='pd-barra'><span style='width:{min(pct, 100):.0f}%'></span></div>"
                       f"<div class='pd-ins-sub'>{_fmt(q)} pendentes de {_fmt(env_t)} enviados ({pct:.0f}%)</div></div>")
        _md(linhas)

    # ---- Tabela por base ----
    st.write("")
    with st.container(key="ad-box-pd-tab"):
        _md(f"<div class='ad-tit'>Pendência por base<span>{_fmt(len(por_base))} base(s) · ordenadas pelo valor</span></div>")
        if por_base.empty:
            _md("<div class='ad-vazio'>Nenhuma base com pendência nos filtros escolhidos.</div>")
        else:
            ver_contest = _eh_admin()  # contestações: só o admin (o GDL também abre esta tela)
            cab = (["Base", "Enviado", "Recebido", "Em trânsito"] + [f"{NOME[t]} pend." for t in tipos]
                   + ["Valor pendente", "% devolvido", "E-mail", "Último e-mail"] + (["Contestação"] if ver_contest else []))

            def _col_contest(d) -> str:
                c = contest.get(dp._normalizar(d))
                if not c:
                    return "<td>—</td>"
                cls = "verde" if c["respondido"] else "amarelo"
                return (f"<td><span class='ad-pill {cls}' title='{_e(c['mensagem'])}'>{_e(c['numero'])}"
                        f"{' · respondida' if c['respondido'] else ' · aberta'}</span></td>")
            corpo = "".join(
                f"<tr><td>{_e(d)}{_CHIP_SO_SACAS if dp._normalizar(d) in so_sacas else ''}</td>"
                f"<td>{_fmt(r['enviado'])}</td><td>{_fmt(r['recebido'])}</td>"
                f"<td>{_fmt(r['transito'])}</td>"
                + "".join(f"<td class='b'>{_fmt(r[t])}</td>" for t in tipos)
                + f"<td class='b'>{dp.fmt_brl(r['valor'])}</td><td>{r['taxa']:.0f}%</td>"
                + (f"<td><span class='ad-pill verde'>Sim</span></td>" if emails.get(d) else "<td><span class='ad-pill vermelho'>Sem e-mail</span></td>")
                + f"<td>{_e(ult_email.get(dp._normalizar(d), '—'))}</td>" + (_col_contest(d) if ver_contest else "")
                + "</tr>"
                for d, r in por_base.iterrows())
            tot = por_base.sum(numeric_only=True)
            rod = ("<tr class='tot'><td>Total</td>" + f"<td>{_fmt(tot['enviado'])}</td><td>{_fmt(tot['recebido'])}</td>"
                   + f"<td>{_fmt(tot['transito'])}</td>"
                   + "".join(f"<td>{_fmt(tot[t])}</td>" for t in tipos) + f"<td>{dp.fmt_brl(tot['valor'])}</td><td></td><td></td>"
                   + "<td></td>" + (f"<td>{_fmt(len(contest))} contestação(ões)</td>" if ver_contest else "") + "</tr>")
            _md("<div class='ad-grade'><table class='ad-t2'><thead><tr>" + "".join(f"<th>{_e(c)}</th>" for c in cab)
                + f"</tr></thead><tbody>{corpo}{rod}</tbody></table></div>")
            st.download_button("Exportar Excel",
                               _excel_pendencias_insumos(
                                   v, tipos, f"Pendências — {comp_rot}",
                                   f"Devolvido = recebido no CD · o pendente só baixa quando o CD confirma o recebimento · "
                                   f"gerado em {dp.agora_sp():%d/%m/%Y %H:%M}",
                                   so_sacas=(_so_sacas_por_base(mes, pr, op_sel or None) if _eh_admin() else None),
                                   rot_mes=comp_rot),
                               file_name=f"pendencias_{mes}.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               icon=":material/download:", key="ad-pd-xlsx")

    # ---- Auditoria: G/P que o sistema lançou para as bases "só sacas" (só admin) ----
    if _eh_admin() and so_sacas_f:
        ss_tab = _so_sacas_por_base(mes, pr, op_sel or None)
        st.write("")
        with st.container(key="ad-box-pd-so-sacas"):
            _md("<div class='ad-tit'>Gaylords e pallets no sistema · não cobrados"
                f"<span>número real da aba Envios em {_e(comp_rot)} · bases que recebem só sacas</span></div>")
            if ss_tab.empty:
                _md("<div class='ad-vazio'>"
                    + (f"Regra vale a partir de {_e(_ROT_SO_SACAS)}." if mes < dp.SO_SACAS_DESDE else
                       "O sistema não lançou gaylords nem pallets para essas bases neste mês.") + "</div>")
            else:
                nomes_ss = _nomes_operacao()
                corpo = "".join(
                    f"<tr><td>{_e(d)}</td><td>{_e(nomes_ss.get(dp._normalizar(d), '') or '—')}</td>"
                    f"<td class='b'>{_fmt(r['GAYLORD'])}</td><td class='b'>{_fmt(r['PALLET'])}</td>"
                    f"<td class='b'>{dp.fmt_brl(r['valor'])}</td></tr>"
                    for d, r in ss_tab.iterrows())
                rod = (f"<tr class='tot'><td>Total</td><td>{_fmt(len(ss_tab))} base(s)</td>"
                       f"<td>{_fmt(ss_tab['GAYLORD'].sum())}</td><td>{_fmt(ss_tab['PALLET'].sum())}</td>"
                       f"<td>{dp.fmt_brl(ss_tab['valor'].sum())}</td></tr>")
                _md("<div class='ad-grade'><table class='ad-t2'><thead><tr><th>Base</th><th>Operação</th>"
                    "<th>Gaylords</th><th>Pallets</th><th>Valor não cobrado</th></tr></thead>"
                    f"<tbody>{corpo}{rod}</tbody></table></div>")
                st.caption("Esses itens não entram no saldo, nas pendências nem na cobrança. "
                           "Também vão na aba “Só sacas · sistema” do Excel exportado.")

    # E-mail às bases e fechamento da competência: só o administrador.
    if not _eh_admin():
        return

    # ---- E-mail de pendências ----
    st.write("")
    grupos = []
    pend_mail = base[base["cobravel"] > 0]
    if op_sel:
        pend_mail = pend_mail[pend_mail["destino"].astype(str).isin(op_sel)]
    for d, g in pend_mail.groupby("destino"):
        grupos.append({"destino": str(d), "total": int(g["cobravel"].sum()), "emails": dp.emails_por_destino(d),
                       "itens": [{"tipo": r["tipo"], "enviado": int(r["enviado"]), "devolvido": int(r["devolvido"]),
                                  "pendente": int(r["cobravel"])} for _, r in g.iterrows()]})
    com_email = [g for g in grupos if g["emails"]]
    with st.container(key="ad-box-pd-mail"):
        _md(f"<div class='ad-tit'>Enviar e-mail de pendências<span>{len(com_email)} de {len(grupos)} base(s) com e-mail cadastrado</span></div>")
        if not grupos:
            _md("<div class='ad-vazio'>Nenhuma base com pendência para avisar.</div>")
        elif not emailer.smtp_configurado():
            st.warning("Configure o servidor de e-mail em Configurações para enviar as pendências.")
        else:
            c1, c2 = st.columns([2.2, 1], vertical_alignment="bottom")
            ops_mail = {f"{g['destino']} · {_fmt(g['total'])} pendentes": g for g in com_email}
            # Bases que já receberam hoje o e-mail desta competência (para reenviar só o que faltou).
            hoje = dp.agora_sp().strftime("%Y-%m-%d")
            try:
                ja_hoje = {str(e.get("destino", "")) for e in dados.ler_emails()
                           if str(e.get("tipo", "")) == "pendencia" and str(e.get("competencia", "")) == str(mes)
                           and str(e.get("data", "")).startswith(hoje)}
            except Exception:  # noqa: BLE001
                ja_hoje = set()
            faltam = [g for g in com_email if g["destino"] not in ja_hoje]
            op_todas = f"Todas as bases com e-mail ({len(com_email)})"
            op_faltam = f"Só as que ainda não receberam hoje ({len(faltam)})"
            opcoes = [op_todas] + ([op_faltam] if ja_hoje and faltam else []) + list(ops_mail)
            alvo = c1.selectbox("Destinatários", opcoes, key="ad-pd-mail-alvo")
            if c2.button("Enviar e-mail", icon=":material/send:", type="primary", key="ad-pd-mail-btn", width="stretch"):
                envio = ([ops_mail[alvo]] if alvo in ops_mail else faltam if alvo == op_faltam else com_email)
                ok_n, falhas, enviados = 0, [], []
                nomes_op = _nomes_operacao()
                quem_env = (st.session_state.get("usuario") or {}).get("nome", "")
                with st.spinner(f"Enviando {len(envio)} e-mail(s)... pode levar alguns minutos."), emailer.sessao_smtp():
                    for g in envio:
                        nome_op = nomes_op.get(dp._normalizar(g["destino"]), "")
                        ok, msg = emailer.enviar_pendencia(
                            g["emails"][0], f"{nome_op} ({g['destino']})" if nome_op else g["destino"],
                            g["itens"], g["total"], precos=pr,
                            competencia_label=comp_rot, destinatarios_adicionais=g["emails"][1:],
                            prazo=f"{prazo:%d/%m/%Y}", competencia=mes)
                        if ok:
                            ok_n += 1
                            valor_g = sum(_valor_it(i["pendente"], i["tipo"], pr) for i in g["itens"])
                            enviados.append({
                                "data": dp.agora_sp().strftime("%Y-%m-%d %H:%M:%S"), "tipo": "pendencia",
                                "destino": g["destino"], "competencia": mes, "para": ", ".join(g["emails"]),
                                "cc": ", ".join([emailer.EMAIL_COPIA_FIXA] + emailer.COPIAS_PENDENCIA),
                                "assunto": f"Pendência de devolução · {g['destino']} · {comp_rot}",
                                "itens": int(g["total"]), "valor": round(valor_g, 2), "enviado_por": quem_env})
                        else:
                            falhas.append(f"{g['destino']}: {msg}")
                try:  # o histórico não pode impedir o envio: se falhar, só avisa
                    dados.registrar_emails(enviados)
                except Exception as e:  # noqa: BLE001
                    st.warning(f"E-mails enviados, mas não foi possível registrar no histórico: {e}")
                if ok_n:
                    st.success(f"{ok_n} e-mail(s) de pendência de {comp_rot} enviado(s).")
                for fa in falhas:
                    st.error(fa)
            sem = [g["destino"] for g in grupos if not g["emails"]]
            if sem:
                st.caption("Sem e-mail cadastrado (não recebem): " + ", ".join(sem))

    # ---- Resumo de TODAS as bases com saldo pendente para os GDL ----
    st.write("")
    with st.container(key="ad-box-pd-gdl"):
        gdls = [str(u.get("email", "")).strip() for u in dados.ler_usuarios()
                if str(u.get("perfil", "")).lower() == "gdl" and u.get("ativo") and str(u.get("email", "")).strip()]
        _md(f"<div class='ad-tit'>Enviar resumo de TODAS as pendências para os GDL<span>{len(gdls)} GDL com e-mail · "
            f"{_fmt(len(por_base))} base(s) do filtro com pendência · {dp.fmt_brl(por_base['valor'].sum())}</span></div>")
        if not gdls:
            st.caption("Nenhum usuário GDL ativo com e-mail cadastrado (Bases e usuários).")
        elif por_base.empty:
            st.caption("Nenhuma base com saldo pendente nos filtros escolhidos.")
        else:
            st.caption("Lista todas as bases com saldo pendente (não recebido no CD) em "
                       f"{comp_rot}, respeitando os filtros acima. Cópia para materiais@loggi.com.")
            if st.button(f"Enviar todas as pendências de {comp_rot} para os GDL", icon=":material/forward_to_inbox:",
                         key="ad-pd-gdl"):
                nomes_gdl = _nomes_operacao()
                linhas_gdl = [{
                    "sigla": str(d), "nome": nomes_gdl.get(dp._normalizar(d), "") or "",
                    "enviado": int(r["enviado"]), "recebido": int(r["recebido"]), "transito": int(r["transito"]),
                    **{t_: int(r[t_]) if t_ in por_base.columns else 0 for t_ in TIPOS},
                    "total": int(r["pendente"]), "valor": float(r["valor"]),
                } for d, r in por_base.iterrows()]  # já ordenado pelo valor
                with st.spinner("Enviando resumo..."):
                    ok, msg = emailer.enviar_resumo_pendencias_gdl(gdls, comp_rot, f"{prazo:%d/%m/%Y}", linhas_gdl)
                if ok:
                    u = st.session_state.get("usuario") or {}
                    dados.registrar_alerta({
                        "data": dp.agora_sp().strftime("%Y-%m-%d %H:%M:%S"), "destino": "RESUMO PENDÊNCIAS GDL",
                        "situacao": comp_rot, "dias_sem_devolver": "", "pendente": int(por_base["pendente"].sum()),
                        "email": ", ".join(gdls), "enviado_por": u.get("nome", "")})
                    try:
                        dados.registrar_emails([{
                            "data": dp.agora_sp().strftime("%Y-%m-%d %H:%M:%S"), "tipo": "resumo_pendencias_gdl",
                            "destino": "TODAS", "competencia": mes, "para": ", ".join(gdls),
                            "cc": emailer.EMAIL_COPIA_FIXA,
                            "assunto": f"Leves com saldo pendente · {comp_rot}", "itens": int(por_base["pendente"].sum()),
                            "valor": round(float(por_base["valor"].sum()), 2), "enviado_por": u.get("nome", "")}])
                    except Exception:  # noqa: BLE001
                        pass
                    st.success(f"Resumo enviado para {len(gdls)} GDL ({len(linhas_gdl)} bases, "
                               f"{dp.fmt_brl(por_base['valor'].sum())}).")
                else:
                    st.error(msg)

    # ---- E-mail de fechamento para os GDL (antes de registrar a cobrança) ----
    if fechavel and not fechada:
        st.write("")
        _email_fechamento_gdl(base, mes, comp_rot, prazo, gdls, pr)

    # ---- Fechamento da competência (baixa definitiva) ----
    st.write("")
    with st.container(key="ad-box-pd-fecha"):
        _md(f"<div class='ad-tit'>Fechar cobrança de {_e(comp_rot)}<span>registra o pendente como cobrado e dá baixa</span></div>")
        # Cobra só o que NÃO foi recebido no CD até o prazo (mesma conta da tela):
        # o que ainda estiver em trânsito no fechamento também é cobrado.
        total_cobravel = int(base["pend"].sum())  # sempre todas as bases e insumos
        total_transito = int(base["transito"].sum())
        if fechada:
            st.success(f"{comp_rot} já foi fechada. Os itens cobrados receberam baixa e não aceitam mais devolução.")
        elif not fechavel:
            st.info(f"Ainda dentro do prazo de devolução (até {prazo:%d/%m/%Y}). O fechamento fica disponível depois dessa data.")
        elif total_cobravel == 0:
            st.caption("Nenhum item pendente nesta competência. Nada a fechar.")
        else:
            valor_total = float(base["valor"].sum())
            aviso_transito = (
                f" Inclui <b>{_fmt(total_transito)}</b> itens registrados pelos Leves que <b>não foram recebidos no CD "
                f"até {prazo:%d/%m/%Y}</b> (em trânsito): também serão cobrados."
                if total_transito else ""
            )
            _md(f"<div class='pd-faixa amarelo'>Ao fechar, <b>{_fmt(total_cobravel)}</b> itens de <b>todas as bases</b> "
                f"({dp.fmt_brl(valor_total)}) não recebidos no CD serão registrados como cobrados e recebem "
                f"<b>baixa definitiva</b>: saem do saldo e não aceitam mais devolução.{aviso_transito}</div>")
            confirma = st.checkbox("Confirmo o fechamento desta competência (ação irreversível).", key=f"ad-pd-conf-{mes}")
            if st.button("Registrar cobrança e dar baixa", icon=":material/gavel:", type="primary",
                         disabled=not confirma, key=f"ad-pd-fechar-{mes}"):
                from datetime import datetime
                agora = datetime.now(dp.TZ).strftime("%Y-%m-%d %H:%M:%S")
                quem = (st.session_state.get("usuario") or {}).get("nome", "admin")
                cobraveis = base[base["pend"] > 0]
                rows = [{"id": f"COB-{mes}-{i:03d}", "data": agora, "competencia": mes, "destino": r["destino"],
                         "tipo": r["tipo"], "qtd": int(r["pend"]), "prazo_dias": f"{prazo:%d/%m/%Y}", "gerado_por": quem}
                        for i, (_, r) in enumerate(cobraveis.iterrows(), start=1)]
                dados.registrar_cobrancas(rows)
                st.success(f"Cobrança de {comp_rot} registrada. Itens baixados.")
                st.rerun()

def _email_fechamento_gdl(base: pd.DataFrame, mes: str, comp_rot: str, prazo, gdls: list[str], pr: dict) -> None:
    """Envia aos GDL o fechamento da competência (todas as bases, todos os insumos),
    com a planilha das pendências anexada e o prazo de 3 dias úteis para contestar."""
    import emailer

    b = base[base["pend"] > 0].copy()
    nomes = _nomes_operacao()
    piv = b.pivot_table(index="destino", columns="tipo", values="pend", aggfunc="sum", fill_value=0) \
        .reindex(columns=TIPOS, fill_value=0)
    agg = b.groupby("destino").agg(total=("pend", "sum"), valor=("valor", "sum")).join(piv) \
        .sort_values(["valor", "total"], ascending=False)
    contestar_ate = dp.somar_dias_uteis(dp.agora_sp(), 3)
    with st.container(key="ad-box-pd-fech-gdl"):
        gdls = emailer.DESTINOS_FECHAMENTO or gdls
        _md(f"<div class='ad-tit'>Enviar fechamento de {_e(comp_rot)} para os GDL<span>"
            f"{_fmt(len(agg))} base(s) a cobrar · {dp.fmt_brl(agg['valor'].sum())}</span></div>")
        if not gdls:
            st.caption("Nenhum destinatário configurado para o fechamento.")
            return
        if agg.empty:
            st.caption("Nenhuma base com insumo pendente nesta competência.")
            return
        st.caption(f"Todas as bases e insumos (não usa os filtros acima). Prazo para os GDL contestarem: até "
                   f"{contestar_ate:%d/%m/%Y} (3 dias úteis); depois, chamado para o time contábil. "
                   f"Para: {', '.join(gdls)}, com cópia para materiais@loggi.com e a planilha das pendências anexada. "
                   "Envie antes de registrar a cobrança.")
        if not st.button(f"Enviar fechamento de {comp_rot} para os GDL", icon=":material/outgoing_mail:",
                         key=f"ad-pd-fech-gdl-{mes}"):
            return
        linhas = [{"sigla": str(d), "nome": nomes.get(dp._normalizar(d), "") or "",
                   **{t: int(r[t]) for t in TIPOS}, "total": int(r["total"]), "valor": float(r["valor"])}
                  for d, r in agg.iterrows()]
        # Planilha: resumo por base + detalhe base × insumo.
        resumo_x = pd.DataFrame([{"Base": l["sigla"], "Operação": l["nome"],
                                  **{NOME[t]: l[t] for t in TIPOS},
                                  "Itens pendentes": l["total"], "Valor (R$)": round(l["valor"], 2)} for l in linhas])
        det = b.sort_values(["destino", "tipo"])
        detalhe_x = pd.DataFrame({
            "Base": det["destino"].astype(str), "Operação": det["destino"].map(lambda d: nomes.get(dp._normalizar(d), "")),
            "Insumo": det["tipo"].map(lambda t: NOME.get(t, t)), "Enviado": det["enviado"].astype(int),
            "Recebido no CD": det["devolvido"].astype(int), "Pendente": det["pend"].astype(int),
            "Valor unitário (R$)": det["tipo"].map(lambda t: float(pr.get(t, 0) or 0)),
            "Valor (R$)": det["valor"].round(2)})
        nome_arq = f"Fechamento_{comp_rot.replace('/', '-')}_pendencias.xlsx"
        planilha = _excel_pendencias(resumo_x, detalhe_x, f"Fechamento de {comp_rot} — insumos não recebidos no CD",
                                     ("Por base", "Base x insumo"))
        with st.spinner("Enviando fechamento..."):
            ok, msg = emailer.enviar_fechamento_gdl(gdls, comp_rot, f"{prazo:%d/%m/%Y}", f"{contestar_ate:%d/%m/%Y}",
                                                    linhas, planilha, nome_arq)
        if not ok:
            st.error(msg)
            return
        u = st.session_state.get("usuario") or {}
        try:
            dados.registrar_emails([{
                "data": dp.agora_sp().strftime("%Y-%m-%d %H:%M:%S"), "tipo": "fechamento_gdl",
                "destino": "TODAS", "competencia": mes, "para": ", ".join(gdls), "cc": emailer.EMAIL_COPIA_FIXA,
                "assunto": f"Fechamento · {comp_rot} · contestação até {contestar_ate:%d/%m/%Y}",
                "itens": int(agg["total"].sum()), "valor": round(float(agg["valor"].sum()), 2),
                "enviado_por": u.get("nome", "")}])
        except Exception:  # noqa: BLE001
            pass
        st.success(f"Fechamento de {comp_rot} enviado para {', '.join(gdls)} ({len(linhas)} bases, "
                   f"{dp.fmt_brl(agg['valor'].sum())}). Contestação até {contestar_ate:%d/%m/%Y}.")


def _excel_envios(tab: pd.DataFrame, titulo: str) -> bytes:
    """Planilha .xlsx da tabela de envios, com cabeçalho e linha de total formatados."""
    import io

    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        tab.to_excel(w, index=False, sheet_name="Envios", startrow=1)
        ws = w.sheets["Envios"]
        ws["A1"] = titulo
        ws["A1"].font = Font(bold=True, size=12, color="14213D")
        azul = PatternFill("solid", fgColor="006AFF")
        for c in ws[2]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = azul
            c.alignment = Alignment(horizontal="center")
        ultima = ws.max_row
        for c in ws[ultima]:
            c.font = Font(bold=True)
            c.fill = PatternFill("solid", fgColor="EAF3FF")
        for i, col in enumerate(tab.columns, start=1):
            ws.column_dimensions[get_column_letter(i)].width = max(12, len(str(col)) + 4)
            if i > 2:
                for (cel,) in ws.iter_rows(min_row=3, min_col=i, max_col=i):
                    cel.number_format = "#,##0"
        _estilo_montserrat(ws)
    return buf.getvalue()


def _limpar_filtros_envios() -> None:
    for k in list(st.session_state.keys()):
        if str(k).startswith(("ad-env-dia-", "ad-env-op-")) or k in ("ad-env-mes", "ad-env-ins"):
            del st.session_state[k]


def _envios() -> None:
    minha = _minha_base()
    para = "para a sua base" if minha is not None else "para as bases"
    _md("<div class='ad-h1' style='font-size:27px;font-weight:700'>Visão geral de envios</div>"
        f"<div class='ad-sub' style='font-weight:700'>Insumos enviados pela Loggi {para}, dia a dia.</div>")
    env = _da_minha_base(dp.envios_df())
    if env.empty:
        st.info("Nenhum envio registrado ainda.")
        return
    env = env[env["tipo"].isin(TIPOS)]

    # ---- Filtros: mês, dia, insumo (e operação) ----
    meses = sorted(env["mes"].unique(), reverse=True)
    rot_mes = {dp.rotulo_mes(m): m for m in meses}
    with st.container(key="ad-box-env-filtros"):
        f = (st.columns([1.1, 1.45, 1.3, 1.0], gap="small", vertical_alignment="bottom") if minha is not None
             else st.columns([1.1, 1.45, 1.3, 1.4, 1.0], gap="small", vertical_alignment="bottom"))
        mes_rot = f[0].selectbox("Mês", list(rot_mes), index=0, key="ad-env-mes")
        mes = rot_mes[mes_rot]
        dm = env[env["mes"] == mes]
        dias_disp = sorted(dm["dia"].unique())
        rot_dia = {pd.Timestamp(d).strftime("%d/%m/%Y"): d for d in dias_disp}
        dias_sel = f[1].multiselect("Dia", list(rot_dia), default=[], key=f"ad-env-dia-{mes}",
                                    placeholder="Todos os dias")
        ins_sel = f[2].multiselect("Insumo", [NOME[t].upper() for t in TIPOS], default=[], key="ad-env-ins",
                                   placeholder="Todos os insumos")
        op_sel = []
        if minha is None:
            ops = sorted(dm["destino"].dropna().astype(str).unique())
            op_sel = f[3].multiselect("Operação", ops, default=[], key=f"ad-env-op-{mes}",
                                      placeholder="Todas as operações")
        with f[-1]:
            st.button("Limpar filtros", icon=":material/filter_alt_off:", key="ad-env-limpar",
                      on_click=_limpar_filtros_envios, width="stretch")

    v = dm
    if dias_sel:
        v = v[v["dia"].isin([rot_dia[d] for d in dias_sel])]
    tipos = [t for t in TIPOS if NOME[t].upper() in ins_sel] or TIPOS
    v = v[v["tipo"].isin(tipos)]
    if op_sel:
        v = v[v["destino"].astype(str).isin(op_sel)]

    # ---- Resumo do período ----
    tot = v.groupby("tipo")["total"].sum()
    _md(f"<div class='ad-tit' style='margin-top:14px'>Resumo do período<span>{_e(mes_rot)}"
        + (f" · {len(dias_sel)} dia(s)" if dias_sel else "") + (f" · {len(op_sel)} operação(ões)" if op_sel else "")
        + "</span></div>")
    n_dias = len(dias_sel) if dias_sel else v.loc[v["total"] > 0, "dia"].nunique()

    # Comparação com o mesmo período do mês anterior (até o mesmo dia do mês),
    # para não comparar um mês ainda em andamento com um mês fechado.
    delta_txt, delta_cls = "", "neu"
    if not dias_sel:
        ant = (pd.Period(mes, freq="M") - 1).strftime("%Y-%m")
        da = env[env["mes"] == ant]
        da = da[da["tipo"].isin(tipos)]
        if op_sel:
            da = da[da["destino"].astype(str).isin(op_sel)]
        dia_lim = max((pd.Timestamp(x).day for x in dm["dia"].unique()), default=31)
        da = da[[pd.Timestamp(x).day <= dia_lim for x in da["dia"]]]
        base_ant = float(da["total"].sum())
        nome_ant = dp.rotulo_mes(ant).split("/")[0].lower()
        if base_ant > 0:
            pct = 100 * (float(tot.sum()) - base_ant) / base_ant
            seta = "▲" if pct > 0.5 else ("▼" if pct < -0.5 else "=")
            delta_cls = "up" if pct > 0.5 else ("down" if pct < -0.5 else "neu")
            delta_txt = f"{seta} {abs(pct):.0f}% vs {nome_ant} (até dia {dia_lim})".replace("= 0% ", "igual a ")
        elif not da.empty or tot.sum() > 0:
            delta_txt = f"sem envios em {nome_ant} no mesmo período"

    cards = [
        (_fmt(tot.sum()), "TOTAL DE INSUMOS", f"em {n_dias} dia(s) com envio", delta_txt),
        (_fmt(tot.get("SACA", 0)), "SACAS", f"{_fmt(tot.get('SACA', 0) / n_dias if n_dias else 0)} por dia, em média", ""),
        (_fmt(tot.get("GAYLORD", 0)), "GAYLORDS", f"{_fmt(tot.get('GAYLORD', 0) / n_dias if n_dias else 0)} por dia, em média", ""),
        (_fmt(tot.get("PALLET", 0)), "PALLETS", "1 para cada gaylord enviado", ""),
    ]
    k = st.columns(4, gap="medium")
    for i, (col, (valor, rotulo, sub, dlt)) in enumerate(zip(k, cards)):
        col.markdown(f"<div class='ad-big env{' ad-big-destaque' if i == 0 else ''}'><div class='v'>{valor}</div><div class='l'>{_e(rotulo)}</div>"
                     f"<div class='s'>{_e(sub)}</div>" + (f"<div class='d {delta_cls}'>{_e(dlt)}</div>" if dlt else "")
                     + "</div>", unsafe_allow_html=True)

    # ---- Bases "só sacas": G/P lançados pelo sistema que ficaram fora deste resumo (só admin) ----
    if minha is None and any(t in tipos for t in dp.TIPOS_SEM_SO_SACAS):
        fora = dp.envios_so_sacas_sistema(mes)
        if dias_sel:
            fora = fora[fora["dia"].isin([rot_dia[d] for d in dias_sel if d in rot_dia])]
        if op_sel:
            fora = fora[fora["destino"].astype(str).isin(op_sel)]
        fora = fora[fora["tipo"].isin(tipos)]
        if not fora.empty:
            ft = fora.groupby("tipo")["total"].sum()
            partes = " e ".join(f"{_fmt(ft.get(t, 0))} {NOME[t].lower()}" for t in dp.TIPOS_SEM_SO_SACAS if t in tipos)
            _md(f"<div class='pd-faixa azul'>Fora deste resumo: <b>{partes}</b> lançados pelo sistema para "
                f"{_fmt(fora['destino'].nunique())} base(s) que recebem só sacas · não cobrados "
                "(detalhe em Pendências, chave “Só sacas”).</div>")

    # ---- Saldo a devolver (só para a Leve): liga o que chegou ao que ela precisa fazer ----
    if minha is not None:
        for comp in sorted(dp.competencias_elegiveis(minha)):
            pend = dp.pending_mes_tipo(minha, comp)
            n_pend = sum(int(pend.get(t, 0)) for t in TIPOS)
            if n_pend <= 0:
                continue
            prazo = dp.prazo_devolucao(comp)
            ini_d = dp.agora_sp().normalize() + pd.Timedelta(days=1)
            dias_u = int(sum(1 for d in pd.date_range(ini_d, prazo.normalize()) if d.weekday() < 5)) if prazo.normalize() >= ini_d else 0
            st.write("")
            c1, c2 = st.columns([4, 1], vertical_alignment="center")
            c1.markdown(
                "<div class='env-saldo'><div class='ic'><span class='material-symbols-rounded'>inventory_2</span></div>"
                f"<div><b>{_fmt(n_pend)} itens para devolver de {_e(dp.rotulo_mes(comp))}</b> · prazo {prazo:%d/%m/%Y} "
                f"({'falta 1 dia útil' if dias_u == 1 else f'faltam {dias_u} dias úteis'})</div></div>",
                unsafe_allow_html=True)
            if c2.button("Registrar devolução", icon=":material/assignment_return:", type="primary",
                         key="ad-env-devolver", width="stretch"):
                _ir("Devoluções")
            break

    # ---- Envios por dia: barras empilhadas (pallet = gaylord, então não repete) ----
    por_dia = (v.pivot_table(index="dia", columns="tipo", values="total", aggfunc="sum", fill_value=0)
                 .reindex(columns=tipos, fill_value=0))
    if not dias_sel:  # mostra todos os dias do mês, inclusive os sem envio
        per = pd.Period(mes, freq="M")
        ultimo = dp.envios_atualizados_ate()
        fim_m = min(per.end_time.normalize(), (ultimo if ultimo is not None and pd.notna(ultimo) else dp.agora_sp()).normalize())
        todos = [d.date() for d in pd.date_range(per.start_time, fim_m)]
        por_dia = por_dia.reindex(todos, fill_value=0)
    por_dia = por_dia.sort_index()

    st.write("")
    with st.container(key="ad-box-env-graf"):
        _md(f"<div class='ad-tit'>Envios por dia<span>{_e(mes_rot)}</span></div>")
        if por_dia.empty:
            _md("<div class='ad-vazio'>Sem envios para os filtros escolhidos.</div>")
        else:
            datas = pd.to_datetime(pd.Index(por_dia.index))
            cores = {"SACA": "#006aff", "GAYLORD": "#00baff", "PALLET": "#9cc3ff"}
            barras = [t for t in tipos if not (t == "PALLET" and "GAYLORD" in tipos)]
            fig = go.Figure()
            for t in barras:
                fig.add_trace(go.Bar(
                    x=datas, y=por_dia[t], name=NOME[t], marker=dict(color=cores[t], line=dict(width=0)),
                    hovertemplate=f"{NOME[t]}: %{{y:,.0f}}<extra></extra>",
                ))
            fig = _layout_plotly(fig, 280)
            fig.update_layout(
                barmode="stack", bargap=0.35, margin=dict(l=4, r=4, t=30, b=4), hovermode="x unified",
                font=dict(family="Montserrat, sans-serif", size=12, color="#5b6b82"),
                legend=dict(orientation="h", y=1.14, x=1, xanchor="right", traceorder="normal",
                            font=dict(family="Montserrat, sans-serif", size=12, color="#14213d")),
                hoverlabel=dict(font=dict(family="Montserrat, sans-serif")),
            )
            fig.update_xaxes(tickvals=list(datas), ticktext=[f"{d:%d}" for d in datas], tickangle=0,
                             showgrid=False, showline=False, zeroline=False, ticks="",
                             tickfont=dict(family="Montserrat, sans-serif", size=11, color="#5b6b82"))
            fig.update_yaxes(visible=False, showgrid=False, zeroline=False, rangemode="tozero")
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})

    # ---- Tabela dia a dia (recolhida): só os dias com envio ----
    tab = por_dia[por_dia.sum(axis=1) > 0]
    tab = pd.DataFrame({
        "Dia": [pd.Timestamp(d).strftime("%d/%m/%Y") for d in tab.index],
        "Mês": mes_rot,
        **{NOME[t][:-1] if t != "PALLET" else "Pallet": tab[t].astype(int).values for t in tipos},
    })
    cols_qtd = [c for c in tab.columns if c not in ("Dia", "Mês")]
    total = {"Dia": "Total", "Mês": mes_rot, **{c: int(tab[c].sum()) for c in cols_qtd}}
    tab_total = pd.concat([tab, pd.DataFrame([total])], ignore_index=True)

    st.write("")
    with st.container(key="ad-box-env-tab"):
        with st.expander(f"Ver dia a dia ({_fmt(len(tab))} dia(s) com envio)"):
            corpo = "".join(
                f"<tr><td>{_e(r['Dia'])}</td><td><span class='ad-mes'>{_e(r['Mês'])}</span></td>"
                + "".join(f"<td class='b'>{_fmt(r[c])}</td>" for c in cols_qtd) + "</tr>"
                for _, r in tab.iterrows())
            rodape = ("<tr class='tot'><td>Total</td><td><span class='ad-mes'>" + _e(mes_rot) + "</span></td>"
                      + "".join(f"<td>{_fmt(total[c])}</td>" for c in cols_qtd) + "</tr>")
            cab = "".join(f"<th>{_e(c)}</th>" for c in ["Dia", "Mês"] + cols_qtd)
            _md(f"<div class='ad-grade'><table class='ad-t2'><thead><tr>{cab}</tr></thead>"
                f"<tbody>{corpo}{rodape}</tbody></table></div>")
        sufixo = minha or ("_".join(op_sel)[:40] if op_sel else "todas")
        st.download_button(
            "Exportar Excel", _excel_envios(tab_total, f"Envios — {mes_rot}"),
            file_name=f"envios_{mes}_{sufixo}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            icon=":material/download:", key="ad-env-xlsx",
        )


def _relatorios() -> None:
    from page_5 import page_5
    page_5()


def _configuracoes() -> None:
    """Configurações do portal — mesmas chaves da aba Config usadas pelo page_7."""
    import emailer

    _titulo_grande("Configurações", "Valores dos insumos, e-mail de envio das cobranças e locais de devolução.")
    cfg = dados.get_config()
    msg = st.session_state.pop("_ad_cfg_msg", None)
    if msg:
        st.toast(msg, icon=":material/check_circle:")
        _md(f"<div class='pd-faixa verde'>{_e(msg)}</div>")

    # ---- Valores dos insumos ----
    with st.container(key="ad-box-cfg-precos"):
        _md("<div class='ad-tit'>Valores dos insumos<span>preço unitário usado no saldo, nas pendências e nas cobranças</span></div>")
        with st.form("ad-cfg-precos", border=False):
            tipos = list(dp.CORES_TIPO.keys())
            cols = st.columns(len(tipos) + 1, gap="medium")
            vals = {}
            for col, t in zip(cols, tipos):
                atual = dp._to_float(cfg.get(f"preco_{t}", ""))
                vals[t] = col.number_input(f"{NOME.get(t, t.title()).upper()} (R$)", min_value=0.0, value=float(atual),
                                           step=0.5, format="%.2f", key=f"ad-cfg-preco-{t}")
            with cols[-1]:
                st.write("")
                salvar_precos = st.form_submit_button("Salvar valores", icon=":material/save:", type="primary", width="stretch")
        if salvar_precos:
            dados.set_config({f"preco_{t}": f"{v:.2f}" for t, v in vals.items()})
            st.session_state["_ad_cfg_msg"] = "Valores dos insumos salvos."
            st.rerun()

    st.write("")
    c_mail, c_dest = st.columns([1.35, 1], gap="medium")

    # ---- E-mail de envio (SMTP) ----
    with c_mail, st.container(key="ad-box-cfg-smtp"):
        ok_smtp = emailer.smtp_configurado()
        selo = "<span class='ad-pill verde'>Configurado</span>" if ok_smtp else "<span class='ad-pill vermelho'>Não configurado</span>"
        _md(f"<div class='ad-tit'><div>E-mail de envio {selo}</div><span>usado nos e-mails de pendência e no canal de dúvidas</span></div>")
        with st.form("ad-cfg-smtp", border=False):
            a, b = st.columns([2, 1], gap="small")
            host = a.text_input("Servidor SMTP", value=cfg.get("smtp_host", ""), placeholder="smtp.gmail.com")
            port = b.text_input("Porta", value=cfg.get("smtp_port", "587"), placeholder="587 ou 465")
            a, b = st.columns(2, gap="small")
            user = a.text_input("Usuário (e-mail de login)", value=cfg.get("smtp_user", ""), placeholder="cobranca@empresa.com")
            pwd = b.text_input("Senha de app", value=cfg.get("smtp_password", ""), type="password")
            remetente = st.text_input("Remetente (como aparece para as bases)", value=cfg.get("smtp_from", ""),
                                      placeholder="Portal LEVES <cobranca@empresa.com>")
            a, b = st.columns([1.4, 1], gap="small", vertical_alignment="bottom")
            suporte = a.text_input("E-mail que recebe as dúvidas das bases", value=cfg.get("email_suporte", ""),
                                   placeholder="suporte.leves@empresa.com")
            usar_tls = b.checkbox("Usar TLS (porta 587)",
                                  value=str(cfg.get("smtp_tls", "true")).lower() in ("true", "1", "sim"))
            salvar_smtp = st.form_submit_button("Salvar e-mail", icon=":material/save:", type="primary")
        if salvar_smtp:
            dados.set_config({
                "smtp_host": host.strip(), "smtp_port": port.strip(), "smtp_user": user.strip(),
                "smtp_password": pwd, "smtp_from": remetente.strip(),
                "smtp_tls": "true" if usar_tls else "false", "email_suporte": suporte.strip(),
            })
            st.session_state["_ad_cfg_msg"] = "Configuração de e-mail salva."
            st.rerun()
        st.caption("Use uma senha de app dedicada (não a senha principal do e-mail). "
                   "Ela fica guardada na aba Config da planilha: restrinja quem tem acesso a ela.")

    # ---- Locais de devolução ----
    with c_dest, st.container(key="ad-box-cfg-dest"):
        atuais = [d for d in str(cfg.get("destinos_devolucao", "")).splitlines() if d.strip()]
        _md(f"<div class='ad-tit'>Locais de devolução<span>{len(atuais)} cadastrado(s) · um por linha</span></div>")
        with st.form("ad-cfg-dest", border=False):
            destinos_txt = st.text_area("Locais (sigla - nome)", value=cfg.get("destinos_devolucao", ""), height=300,
                                        placeholder="CAJ2 - XD Cajamar II\nXDRJ - XD Rio de Janeiro III",
                                        label_visibility="collapsed")
            salvar_dest = st.form_submit_button("Salvar locais", icon=":material/save:", type="primary")
        if salvar_dest:
            dados.set_config({"destinos_devolucao": destinos_txt.strip()})
            st.session_state["_ad_cfg_msg"] = "Locais de devolução salvos."
            st.rerun()

    # ---- Testes de e-mail ----
    st.write("")
    with st.container(key="ad-box-cfg-teste"):
        _md("<div class='ad-tit'>Testar o e-mail<span>confira a conexão antes de enviar cobranças</span></div>")
        t1, t2, t3 = st.columns([1, 1, 2], gap="small", vertical_alignment="bottom")
        if t1.button("Testar conexão", icon=":material/lan:", key="ad-cfg-conexao", width="stretch"):
            with st.spinner("Testando conexão com o servidor..."):
                st.session_state["_ad_cfg_conexao"] = emailer.diagnosticar_conexao()
        if t2.button("Testar login", icon=":material/key:", key="ad-cfg-auth", width="stretch"):
            with st.spinner("Validando usuário e senha..."):
                st.session_state["_ad_cfg_auth"] = emailer.diagnosticar_autenticacao()
        with t3:
            d1, d2 = st.columns([2, 1], gap="small", vertical_alignment="bottom")
            destino_teste = d1.text_input("Enviar e-mail de teste para", placeholder="seu@email.com", key="ad-cfg-teste-dest")
            if d2.button("Enviar teste", icon=":material/send:", key="ad-cfg-teste-btn", width="stretch"):
                if not ok_smtp:
                    st.error("Salve o e-mail de envio antes de testar.")
                elif not destino_teste.strip():
                    st.error("Informe para quem enviar o teste.")
                else:
                    ok, m = emailer.enviar_email(destino_teste.strip(), "Teste — Portal LEVES",
                                                 "<p>Este é um <b>e-mail de teste</b> do Portal LEVES. "
                                                 "Se você recebeu, o envio está funcionando.</p>")
                    (st.success if ok else st.error)(m)
        for r in st.session_state.get("_ad_cfg_conexao", []) or []:
            (st.success if r.get("ok") else st.error)(f"Conexão — porta {r.get('porta')} ({r.get('etapa')}): {r.get('detalhe')}")
        auth_res = st.session_state.get("_ad_cfg_auth")
        if auth_res:
            for r in auth_res.get("detalhe", []):
                (st.success if r.get("ok") else st.error)(f"Login — porta {r.get('porta')} ({r.get('modo')}): {r.get('detalhe')}")


def _meus_chamados(user: dict) -> None:
    """Para a Leve: os chamados abertos pela própria base e se já foram respondidos."""
    base = _minha_base()
    try:
        df = pd.DataFrame(dados.ler_chamados())
    except Exception:  # noqa: BLE001 — sem a aba, a tela de ajuda continua funcionando
        return
    st.write("")
    with st.container(key="ad-box-aj-meus"):
        if df.empty:
            v = df
        else:
            for c in ("respondido_em", "base", "email", "nova_msg_em"):
                if c not in df.columns:
                    df[c] = ""
            alvo = dp._normalizar(base)
            mail = str(user.get("email", "") or "").strip().lower()
            # da própria base; chamados sem base só entram se vieram do e-mail cadastrado do usuário
            eh_minha = (df["base"].map(dp._normalizar) == alvo) | (
                (df["base"].astype(str).str.strip() == "") & bool(mail)
                & (df["email"].astype(str).str.strip().str.lower() == mail))
            v = df[eh_minha].copy()
            v["dt"] = pd.to_datetime(v["data"], errors="coerce")
            v["dt_resp"] = pd.to_datetime(v["respondido_em"], errors="coerce")
            # Escreveu de novo depois da resposta: volta a aparecer como aguardando.
            v.loc[pd.to_datetime(v["nova_msg_em"], errors="coerce").notna(), "dt_resp"] = pd.NaT
            v = v.dropna(subset=["dt"]).sort_values("dt", ascending=False)
        aguard = int(v["dt_resp"].isna().sum()) if not v.empty else 0
        _md(f"<div class='ad-tit'>Meus chamados<span>{_fmt(len(v))} chamado(s)"
            + (f" · {_fmt(aguard)} aguardando resposta" if aguard else "") + "</span></div>")
        if v.empty:
            _md("<div class='ad-vazio'>Você ainda não abriu nenhum chamado. Quando abrir, ele aparece aqui com a situação.</div>")
            return
        linhas = "".join(
            f"<tr><td class='n'>{_e(r['numero'])}</td><td class='d'>{r['dt']:%d/%m/%Y %H:%M}</td>"
            f"<td class='m' title='{_e1(r['mensagem'])}'>{_e1(r['mensagem'])}</td>"
            + (f"<td class='c'><span class='ch-sel sim'>Respondido em {r['dt_resp']:%d/%m, %H:%M}</span></td>"
               if pd.notna(r["dt_resp"]) else "<td class='c'><span class='ch-sel nao'>Aguardando resposta</span></td>")
            + "</tr>"
            for _, r in v.head(20).iterrows())
        _md("<table class='ch-t'><colgroup><col style='width:110px'><col style='width:140px'><col>"
            "<col style='width:230px'></colgroup><thead><tr><th>Chamado</th><th>Aberto em</th><th>Mensagem</th>"
            f"<th class='c'>Situação</th></tr></thead><tbody>{linhas}</tbody></table>")
        st.caption("A resposta chega no seu e-mail. Se o chamado aparece como respondido, confira a sua caixa de entrada.")


def _ajuda(user: dict) -> None:
    comp_cont = st.session_state.get("_contestar")
    if comp_cont and _minha_base() is not None:
        rot_cont = dp.rotulo_mes(comp_cont)
        _titulo_grande("Contestar valores", f"Explique o que não confere na pendência de {rot_cont}.")
        _md(f"<div class='pd-faixa amarelo'>Contestação da pendência de <b>{_e(rot_cont)}</b> da base "
            f"<b>{_e(_minha_base())}</b>. O time de Materiais recebe e retorna por e-mail. "
            "Se puder, anexe prints ou romaneios.</div>")
        with st.container(key="ad-box-aj"):
            contato.form_contato(key="contestar", nome=user.get("nome", ""), email=user.get("email", ""),
                                 contestacao=rot_cont)
        if st.button("Voltar para Manual e ajuda", icon=":material/arrow_back:", key="ad-cont-voltar"):
            st.session_state.pop("_contestar", None)
            st.rerun()
        _meus_chamados(user)
        return
    _titulo_grande("Manual e ajuda", "Abra um chamado com o suporte ou consulte o manual do portal.")
    c1, c2 = st.columns([1.7, 1], gap="medium")
    with c1, st.container(key="ad-box-aj"):
        _md("<div class='aj-cab'><div class='aj-ic'><span class='material-symbols-rounded'>support_agent</span></div>"
            "<div><b>Abrir chamado</b><span>Conte o que aconteceu e, se puder, anexe um print da tela.</span></div>"
            "<div class='aj-sla'>SLA até 24h úteis</div></div>")
        contato.form_contato(key="admin", nome=user.get("nome", ""), email=user.get("email", ""))
    with c2, st.container(key="ad-box-aj-info"):
        _md("<div class='ad-tit'>Como funciona</div>"
            "<div class='aj-passo'><span>1</span><div><b>Descreva o problema</b>O que você estava fazendo e o que apareceu na tela.</div></div>"
            "<div class='aj-passo'><span>2</span><div><b>Anexe imagens</b>Até 3 prints (PNG ou JPG, até 5 MB cada).</div></div>"
            "<div class='aj-passo'><span>3</span><div><b>Aguarde o retorno</b>Respondemos por e-mail em até <b class='az'>24 horas</b>, somente em dias úteis.</div></div>")
    if _minha_base() is not None:
        _meus_chamados(user)
    st.write("")
    with st.container(key="ad-box-man"):
        a, b, _ = st.columns([2.4, 1.3, 2.7], vertical_alignment="center")
        a.markdown("<div class='ad-ajuda'><div class='ic'><span class='material-symbols-rounded'>menu_book</span></div><div>"
                   "<b>Manual do portal</b><p>Guia completo de uso do Portal Leves, em PDF.</p></div></div>",
                   unsafe_allow_html=True)
        with b:
            manual.botao_manual(key="ad-manual", label="Baixar manual (PDF)")


# ---------------------------------------------------------------------------
# entrada
# ---------------------------------------------------------------------------

def render(user: dict, logout) -> None:
    st.html(_CSS)
    scan_id = st.query_params.get("dev")
    scan_token = st.query_params.get("t")
    if (scan_id and (_eh_admin() or _perfil() == "recebimento")
            and not st.session_state.get("_ad_scan_visto") == scan_id):
        st.session_state["_ad_scan_visto"] = scan_id
        st.session_state[CHAVE] = "Recebimentos"
        st.session_state[CHAVE_SUB] = "Receber no CD"
    contestar = st.query_params.get("contestar")
    if contestar:
        if _perfil() == "operacao" and len(str(contestar)) == 7:
            st.session_state["_contestar"] = str(contestar)
            st.session_state[CHAVE] = "Manual e ajuda"
        try:
            del st.query_params["contestar"]
        except KeyError:
            pass
    ordem = [n for _, itens in _menu() for n, _ in itens]
    pagina = st.session_state.get(CHAVE) or ordem[0]
    if pagina not in ordem:  # também barra página de outro perfil guardada na sessão
        pagina = "Envios" if "Envios" in ordem else ordem[0]
    _sidebar(user, pagina, logout)
    try:
        if pagina == "Início":
            _inicio()
        elif pagina == "Devoluções":
            _devolucao_base()
        elif pagina == "Recebimentos":
            _registrar(scan_id, scan_token)
        elif pagina == "Retornos e romaneios":
            _retornos_tela()
        elif pagina == "Envios":
            _envios()
        elif pagina == "Indicadores":
            _indicadores()
        elif pagina == "Acompanhamento":
            _acompanhamento()
        elif pagina == "Chamados":
            _chamados()
        elif pagina == "Cobranças":
            _conciliacao_cobrancas()
        elif pagina == "Pendências":
            _pendencias()
        elif pagina == "Bases e usuários":
            _bases()
        elif pagina == "Relatórios":
            _relatorios()
        elif pagina == "Configurações":
            _configuracoes()
        else:
            _ajuda(user)
    except Exception as e:  # noqa: BLE001
        st.error(f"Não foi possível carregar esta tela: {e}")
    # As telas antigas injetam o próprio CSS; reaplicar o do portal por último
    # garante que menu, ícones e barra superior mantenham o visual novo.
    st.html(_CSS_MOLDURA)
