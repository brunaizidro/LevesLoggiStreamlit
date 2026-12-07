"""
auth.py — Autenticação do Portal LEVES

Padrão de senha:
    SHA-256(salt + senha)

Compatível com a estrutura da aba Usuarios:
    usuario, senha_hash, salt, destino, nome, perfil, ativo,
    criado_em, email, primeiro_acesso, codigo_recuperacao_hash,
    codigo_expira_em
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone
from html import escape

import data_extraction as sheets
import emailer


# ---------------------------------------------------------------------------
# PERFIS
# ---------------------------------------------------------------------------

PERFIL_ADM = "admin"
PERFIL_OP = "operacao"
PERFIL_RECEB = "recebimento"
PERFIL_GDL = "gdl"

PERFIS_VALIDOS = (
    PERFIL_ADM,
    PERFIL_OP,
    PERFIL_RECEB,
    PERFIL_GDL,
)


# ---------------------------------------------------------------------------
# SENHA
# ---------------------------------------------------------------------------

def gerar_salt() -> str:
    return os.urandom(16).hex()


def hash_senha(senha: str, salt: str) -> str:
    """Mesmo padrão utilizado pelo portal: SHA-256(salt + senha)."""
    return hashlib.sha256((salt + senha).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# NORMALIZAÇÃO
# ---------------------------------------------------------------------------

def normalizar(v) -> str:
    s = "" if v is None else str(v)
    s = s.strip().lower()
    s = unicodedata.normalize("NFD", s)
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def normalizar_perfil(v) -> str:
    s = str(v or "").strip().lower()

    if s in ("admin", "administrador"):
        return PERFIL_ADM
    if s in ("recebimento", "recebedor"):
        return PERFIL_RECEB
    if s in ("gdl", "g.d.l"):
        return PERFIL_GDL

    return PERFIL_OP


# ---------------------------------------------------------------------------
# USUÁRIO
# ---------------------------------------------------------------------------

def buscar_usuario(usuario: str) -> dict | None:
    usuario = (usuario or "").strip().lower()
    if not usuario:
        return None

    for u in sheets.ler_usuarios():
        if u["usuario"] == usuario:
            return u

    return None


# ---------------------------------------------------------------------------
# AUTENTICAÇÃO
# ---------------------------------------------------------------------------

def autenticar(usuario: str, senha: str) -> dict | None:
    """Retorna o dicionário do usuário quando válido; caso contrário, None."""
    usuario = (usuario or "").strip().lower()

    if not usuario or senha is None:
        return None

    try:
        sheets.limpar_cache("usuarios")
    except Exception:
        pass

    u = buscar_usuario(usuario)
    if not u or not u.get("ativo"):
        return None

    salt = str(u.get("salt", ""))
    senha_hash = str(u.get("senha_hash", ""))

    if not salt or not senha_hash:
        return None

    calculado = hash_senha(senha, salt)
    if not hmac.compare_digest(calculado, senha_hash):
        return None

    u["perfil"] = normalizar_perfil(u.get("perfil", ""))
    return u


def diagnosticar_login(
    usuario: str,
    senha: str,
) -> tuple[bool, str, dict | None]:
    """Diagnóstico de login; não deve ser usado para liberar acesso."""
    usuario_original = usuario
    usuario = (usuario or "").strip().lower()

    if not usuario:
        return False, "Digite o usuário.", None
    if senha is None or senha == "":
        return False, "Digite a senha.", None

    try:
        sheets.limpar_cache("usuarios")
    except Exception:
        pass

    try:
        usuarios = sheets.ler_usuarios()
    except Exception as e:
        return False, f"Não foi possível acessar a base de usuários: {e}", None

    u = None
    for item in usuarios:
        if str(item.get("usuario", "")).strip().lower() == usuario:
            u = item
            break

    if not u:
        return False, f'O usuário "{usuario_original}" não foi encontrado na aba Usuarios.', None
    if not u.get("ativo"):
        return False, "O usuário está cadastrado, mas está INATIVO.", u

    salt = str(u.get("salt", "")).strip()
    senha_hash = str(u.get("senha_hash", "")).strip()

    if not salt:
        return False, "O usuário está sem SALT na coluna C.", u
    if not senha_hash:
        return False, "O usuário está sem SENHA_HASH na coluna B.", u

    calculado = hash_senha(senha, salt)
    if not hmac.compare_digest(calculado, senha_hash):
        return False, "A senha informada não corresponde à senha cadastrada.", u

    u["perfil"] = normalizar_perfil(u.get("perfil", ""))
    return True, "Login validado com sucesso.", u


# ---------------------------------------------------------------------------
# ALTERAR SENHA
# ---------------------------------------------------------------------------

def alterar_senha(usuario: str, nova_senha: str) -> tuple[bool, str]:
    usuario = (usuario or "").strip().lower()
    nova_senha = nova_senha or ""

    if not usuario:
        return False, "Usuário inválido."
    if not nova_senha:
        return False, "Digite uma nova senha."
    if len(nova_senha) < 6:
        return False, "A senha deve ter pelo menos 6 caracteres."

    u = buscar_usuario(usuario)
    if not u:
        return False, "Usuário não encontrado."

    novo_salt = gerar_salt()
    novo_hash = hash_senha(nova_senha, novo_salt)
    sheets.atualizar_senha_usuario(u["linha"], novo_hash, novo_salt)

    return True, "Senha alterada com sucesso."


# ---------------------------------------------------------------------------
# CRIAR USUÁRIO
# ---------------------------------------------------------------------------

def criar_usuario(
    usuario,
    senha,
    destino,
    nome,
    perfil=PERFIL_OP,
    email="",
) -> tuple[bool, str]:
    usuario = (usuario or "").strip().lower()
    senha = senha or ""
    destino = (destino or "").strip()
    nome = (nome or "").strip() or usuario
    email = (email or "").strip()
    perfil = normalizar_perfil(perfil)

    if perfil in (PERFIL_ADM, PERFIL_RECEB) and not destino:
        destino = "*"

    if not usuario or not senha or not destino:
        return False, "Usuário, senha e destino são obrigatórios."
    if " " in usuario:
        return False, "O usuário não pode conter espaços."
    if len(senha) < 6:
        return False, "A senha deve ter pelo menos 6 caracteres."
    if email and ("@" not in email or "." not in email.split("@")[-1]):
        return False, "E-mail inválido."
    if buscar_usuario(usuario):
        return False, "Já existe um usuário com esse login."

    salt = gerar_salt()
    sheets.inserir_usuario(
        usuario,
        hash_senha(senha, salt),
        salt,
        destino,
        nome,
        perfil,
        email=email,
    )

    return True, f'Usuário "{usuario}" criado com sucesso.'


# ---------------------------------------------------------------------------
# RECUPERAÇÃO DE SENHA
# ---------------------------------------------------------------------------

def _enviar_email_recuperacao(
    destinatario: str,
    nome: str,
    codigo: str,
) -> None:
    """
    Envia o código usando a configuração SMTP da aba Config do portal.
    A recuperação é enviada somente ao usuário, sem cópia do código para terceiros.
    """
    destinatario = (destinatario or "").strip()
    if not destinatario or "@" not in destinatario:
        raise RuntimeError("O e-mail cadastrado para recuperação é inválido.")

    # Reutiliza a configuração SMTP já usada pelos outros e-mails do portal.
    cfg = emailer.config_smtp()
    obrigatorios = ("smtp_host", "smtp_port", "smtp_user", "smtp_from")
    faltantes = [k for k in obrigatorios if not str(cfg.get(k, "")).strip()]
    if faltantes:
        raise RuntimeError(
            "SMTP não configurado na aba Config. Verifique: "
            + ", ".join(faltantes)
        )

    # Mesmo visual dos demais e-mails do portal: faixa azul, logo da Loggi
    # (imagem embutida), selo e cartão branco. Vai só para o usuário, sem cópia.
    corpo_html = corpo_redefinicao_senha(nome, codigo)
    logo = emailer._logo_loggi()
    if not logo:
        corpo_html = corpo_html.replace("cid:logo_loggi", emailer.LOGO_URL)
    texto = (
        f"Olá, {nome or 'usuário'}!\n\n"
        "Recebemos uma solicitação para redefinir sua senha de acesso ao Portal Leves.\n\n"
        f"Seu código de recuperação é: {codigo}\n\n"
        "O código é válido por 15 minutos e pode ser utilizado uma única vez.\n"
        "Se você não solicitou a redefinição, ignore este e-mail.\n"
    )
    ok, resp = emailer.enviar_email(
        destinatario, "Portal Leves | Redefinição de senha", corpo_html,
        corpo_texto=texto, copia_fixa=False,
        imagens_inline=[("logo_loggi", logo, "image/png")] if logo else None,
    )
    if not ok:
        raise RuntimeError(resp)


def corpo_redefinicao_senha(nome: str, codigo: str) -> str:
    """HTML do e-mail de código de recuperação, no padrão visual do portal."""
    azul, texto, texto2, linha = "#006aff", "#14213d", "#66728a", "#e3e9f2"
    fonte = "Montserrat,Segoe UI,Arial,Helvetica,sans-serif"
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"></head><body style="margin:0;padding:0;background:#f3f6fa">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6fa;padding:28px 12px;font-family:{fonte}">
<tr><td align="center">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid {linha}">
  <tr><td style="height:6px;background:{azul};background-image:linear-gradient(90deg,#00baff,#006aff);font-size:0;line-height:0">&nbsp;</td></tr>
  <tr><td style="padding:26px 32px 8px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="vertical-align:middle"><img src="cid:logo_loggi" alt="Loggi" height="30" style="display:block;height:30px;border:0"></td>
      <td align="right" style="vertical-align:middle;font-size:11px;font-weight:700;color:#8a96aa;letter-spacing:.08em;text-transform:uppercase">Portal Leves · Acesso</td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:18px 32px 4px">
    <span style="display:inline-block;background:#eaf3ff;color:#0050c8;border-radius:999px;padding:5px 12px;font-size:11px;font-weight:800;letter-spacing:.06em;text-transform:uppercase">&#128272; Redefinição de senha</span>
    <div style="font-size:22px;font-weight:800;color:{texto};margin:14px 0 6px;letter-spacing:-.3px">Olá, {escape(nome or "usuário")}</div>
    <div style="font-size:14px;line-height:1.65;color:{texto2}">Recebemos uma solicitação para redefinir a sua senha de acesso ao Portal Leves. Use o código abaixo na tela de login.</div>
  </td></tr>
  <tr><td style="padding:18px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eaf3ff;border:1px solid #cfe2ff;border-radius:12px"><tr>
      <td align="center" style="padding:18px 14px 20px">
        <div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em">Código de recuperação</div>
        <div style="font-size:34px;font-weight:800;color:{azul};letter-spacing:8px;margin-top:6px">{escape(codigo)}</div>
      </td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:16px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fff4d6;border:1px solid #f5d28a;border-radius:12px"><tr>
      <td style="padding:12px 18px;font-size:13px;line-height:1.6;color:#7a4f00">&#9201; Válido por <b>15 minutos</b> e só pode ser usado <b>uma vez</b>.</td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:22px 32px 26px">
    <div style="border-top:1px solid {linha};padding-top:14px;font-size:11px;color:#97a2b4;line-height:1.6">
      Se você não pediu a redefinição, ignore este e-mail: sua senha continua a mesma. Mensagem automática do Portal Leves · Loggi.
    </div>
  </td></tr>
</table>
</td></tr></table></body></html>"""


def buscar_usuario_por_email(email: str, usuario: str) -> dict | None:
    """Localiza a conta ativa pelo par login + e-mail, permitindo e-mail compartilhado."""
    email = (email or "").strip().lower()
    usuario = (usuario or "").strip().lower()
    if not email or "@" not in email or not usuario:
        return None

    # Evita usar uma lista de usuários desatualizada durante a recuperação.
    try:
        sheets.limpar_cache("usuarios")
    except Exception:
        pass

    from data_processing import separar_emails  # a célula pode ter mais de um e-mail

    encontrados = [
        u for u in sheets.ler_usuarios()
        if u.get("ativo")
        and str(u.get("usuario", "")).strip().lower() == usuario
        and email in separar_emails(u.get("email", ""))
    ]
    if len(encontrados) != 1:
        return None
    # O código vai só para o e-mail digitado (um dos cadastrados), não para a célula inteira.
    return {**encontrados[0], "email": email}


def solicitar_recuperacao_por_email(
    email: str,
    usuario: str,
) -> tuple[bool, str, str]:
    """Solicita recuperação validando o login e o e-mail da mesma conta."""
    u = buscar_usuario_por_email(email, usuario)
    mensagem = (
        "Se os dados informados corresponderem a uma conta ativa, "
        "enviaremos um código de recuperação para o e-mail cadastrado."
    )
    if not u:
        # Resposta genérica para não revelar se o login ou o e-mail existe.
        return True, mensagem, ""

    ok, retorno = solicitar_recuperacao(u["usuario"], email_destino=u["email"])
    return ok, retorno, u["usuario"]


def solicitar_recuperacao(usuario: str, email_destino: str = "") -> tuple[bool, str]:
    usuario = (usuario or "").strip().lower()
    u = buscar_usuario(usuario)

    mensagem = (
        "Se os dados informados forem válidos, enviaremos um código de "
        "recuperação para o e-mail cadastrado."
    )

    # Resposta genérica para não revelar se o login existe.
    if not u or not u.get("ativo") or not u.get("email"):
        return True, mensagem

    codigo = f"{secrets.randbelow(1_000_000):06d}"
    codigo_hash = hash_senha(codigo, u["salt"])
    expira_em = (
        datetime.now(timezone.utc) + timedelta(minutes=15)
    ).isoformat()

    # Grava o código para que possa ser validado no fluxo de redefinição.
    sheets.salvar_codigo_recuperacao(u["linha"], codigo_hash, expira_em)

    try:
        from data_processing import separar_emails

        # Com mais de um e-mail na célula: vai para o digitado; sem ele, para o primeiro cadastrado.
        cadastrados = separar_emails(u["email"])
        destino_email = email_destino if email_destino in cadastrados else (cadastrados[0] if cadastrados else u["email"])
        _enviar_email_recuperacao(
            destino_email,
            u.get("nome", ""),
            codigo,
        )
    except Exception:
        # Invalida o código caso o envio falhe, para não deixar código inutilizável ativo.
        try:
            sheets.limpar_codigo_recuperacao(u["linha"])
        except Exception:
            pass
        raise

    return True, mensagem


def redefinir_senha_com_codigo(
    usuario: str,
    codigo: str,
    nova_senha: str,
) -> tuple[bool, str]:
    usuario = (usuario or "").strip().lower()
    codigo = (codigo or "").strip()
    nova_senha = nova_senha or ""

    if len(codigo) != 6 or not codigo.isdigit():
        return False, "Digite o código de 6 dígitos."
    if len(nova_senha) < 6:
        return False, "A nova senha deve ter pelo menos 6 caracteres."

    u = buscar_usuario(usuario)
    if not u or not u.get("ativo"):
        return False, "Código inválido ou expirado."

    codigo_hash = u.get("codigo_recuperacao_hash", "")
    expira_em = u.get("codigo_expira_em", "")
    if not codigo_hash or not expira_em:
        return False, "Código inválido ou expirado."

    try:
        expira = datetime.fromisoformat(str(expira_em).replace("Z", "+00:00"))
        if expira.tzinfo is None:
            expira = expira.replace(tzinfo=timezone.utc)
    except ValueError:
        return False, "Código inválido ou expirado."

    if datetime.now(timezone.utc) > expira:
        sheets.limpar_codigo_recuperacao(u["linha"])
        return False, "Código inválido ou expirado."

    calculado = hash_senha(codigo, u["salt"])
    if not hmac.compare_digest(calculado, codigo_hash):
        return False, "Código inválido ou expirado."

    novo_salt = gerar_salt()
    novo_hash = hash_senha(nova_senha, novo_salt)
    sheets.atualizar_senha_usuario(u["linha"], novo_hash, novo_salt)
    sheets.limpar_codigo_recuperacao(u["linha"])

    return True, "Senha redefinida com sucesso."
