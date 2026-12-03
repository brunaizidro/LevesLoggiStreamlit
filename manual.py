"""
manual.py — disponibiliza o PDF de treinamento (padrão de devolução) no app.

O arquivo fica em assets/manual_devolucao.pdf e é oferecido como download.
"""

from __future__ import annotations

import os

import streamlit as st

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "manual_devolucao.pdf")
NOME_DOWNLOAD = "Padrao_Devolucao_de_Insumos.pdf"


@st.cache_data(show_spinner=False)
def _bytes() -> bytes | None:
    if os.path.exists(_PATH):
        with open(_PATH, "rb") as f:
            return f.read()
    return None


def disponivel() -> bool:
    return _bytes() is not None


def botao_manual(key: str, label: str = "Baixar manual em PDF"):
    data = _bytes()
    if not data:
        return
    st.download_button(label, data, file_name=NOME_DOWNLOAD, mime="application/pdf",
                       key=key)


# Manual do portal para a operação Leve (passo a passo com prints), exportado
# da apresentação "Manual do Portal Leves – Operação Leve" no Google Drive.
# Para atualizar: baixe a apresentação em PDF e substitua este arquivo.
_PATH_PORTAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "manual_portal_leves.pdf")
NOME_DOWNLOAD_PORTAL = "Manual_Portal_Leves.pdf"


@st.cache_data(show_spinner=False)
def _bytes_portal() -> bytes | None:
    if os.path.exists(_PATH_PORTAL):
        with open(_PATH_PORTAL, "rb") as f:
            return f.read()
    return None


def botao_manual_portal(key: str, label: str = "Manual do portal (PDF)", **kwargs):
    data = _bytes_portal()
    if not data:
        return
    st.download_button(label, data, file_name=NOME_DOWNLOAD_PORTAL, mime="application/pdf",
                       key=key, **kwargs)
