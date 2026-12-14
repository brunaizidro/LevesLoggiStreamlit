"""
emailer.py — envio de e-mail via SMTP (configurado pelo admin no app).
"""

from __future__ import annotations

import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, parseaddr

import data_extraction as dados

CAMPOS_OBRIGATORIOS = ["smtp_host", "smtp_port", "smtp_user", "smtp_from"]
LOGO_URL = "https://raw.githubusercontent.com/brunaizidro/LevesLoggiStreamlit/master/image_simbolo_lebre.png"
EMAIL_COPIA_FIXA = "materiais@loggi.com"
# Aviso nos e-mails às bases: foto do veículo carregado é obrigatória ao registrar a devolução.
AVISO_FOTO_TXT = ("Foto obrigatória: ao registrar a devolução no portal, anexe a foto do veículo carregado, "
                  "mostrando a placa e os insumos. Sem a foto, o portal não registra a devolução.")
AVISO_FOTO_HTML = (
    '<tr><td style="padding:16px 32px 0"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
    'style="background:#fff4d6;border:1px solid #f5d28a;border-radius:12px"><tr>'
    '<td style="padding:14px 18px;font-size:14px;line-height:1.6;color:#7a4f00">'
    '📸 <b>Foto obrigatória.</b> Ao registrar a devolução no portal, anexe a '
    '<b>foto do veículo carregado</b>, mostrando a <b>placa</b> e os <b>insumos</b>. '
    'Sem a foto, o portal não registra a devolução.'
    '</td></tr></table></td></tr>'
)
# Endereço do portal oficial (botões dos e-mails).
PORTAL_URL = "https://levesloggiapp-1.streamlit.app/"
# Quem recebe o e-mail de fechamento da competência (todos visíveis; materiais@ em cópia).
DESTINOS_FECHAMENTO = ["gestao.leves@loggi.com", "panmera.goncalves@loggi.com"]
# Cópias extras (CC visível) só do e-mail de pendência para o Leve, além de materiais@.
COPIAS_PENDENCIA = ["gabrielle.batista@loggi.com"]


def config_smtp() -> dict:
    return dados.get_config()


def smtp_configurado() -> bool:
    c = config_smtp()
    return all(str(c.get(k, "")).strip() for k in CAMPOS_OBRIGATORIOS)


def _abrir_conexao(c: dict):
    """Abre conexão SMTP respeitando o modo de segurança da porta configurada.

    Porta 465 usa SSL desde o início. Outras portas usam SMTP e STARTTLS
    quando smtp_tls estiver habilitado (padrão para a porta 587).
    """
    host = str(c.get("smtp_host", "")).strip()
    port = int(str(c.get("smtp_port", "587")).strip() or 587)
    usar_tls = str(c.get("smtp_tls", "true")).strip().lower() in (
        "true", "1", "sim", "yes", "on"
    )

    if not host:
        raise ValueError("Host SMTP não informado na aba Config.")
    if not 1 <= port <= 65535:
        raise ValueError(f"Porta SMTP inválida: {port}.")

    contexto = ssl.create_default_context()
    server = None
    try:
        if port == 465:
            server = smtplib.SMTP_SSL(
                host, port, timeout=30, context=contexto
            )
        else:
            server = smtplib.SMTP(host, port, timeout=30)
            server.ehlo()
            if usar_tls:
                server.starttls(context=contexto)
                server.ehlo()

        user = str(c.get("smtp_user", "")).strip()
        pwd = str(c.get("smtp_password", ""))
        if user:
            server.login(user, pwd)

        return server
    except Exception:
        if server is not None:
            try:
                server.close()
            except Exception:
                pass
        raise


# ---- Envio em lote: uma conexão SMTP para vários e-mails ----
# O Gmail derruba a conexão ("Connection unexpectedly closed") quando o portal abre
# um login novo por e-mail, em sequência. Dentro de `with sessao_smtp():` todos os
# envios reaproveitam a mesma conexão (renovada a cada MSGS_POR_CONEXAO e-mails).
_SESSAO: dict = {"ativa": False, "server": None, "enviadas": 0}
MSGS_POR_CONEXAO = 40
ESPERAS_RECONEXAO = (5, 20, 45)  # segundos entre novas tentativas de conexão


class sessao_smtp:
    def __enter__(self):
        _SESSAO.update(ativa=True, server=None, enviadas=0)
        return self

    def __exit__(self, *_):
        _fechar_sessao()
        _SESSAO["ativa"] = False
        return False


def _fechar_sessao() -> None:
    server = _SESSAO.get("server")
    _SESSAO.update(server=None, enviadas=0)
    if server is not None:
        try:
            server.quit()
        except Exception:
            try:
                server.close()
            except Exception:
                pass


def _conexao_com_retentativa(c: dict):
    """Abre a conexão; se o servidor recusar, espera um pouco e tenta de novo."""
    import time

    ultimo = None
    for espera in (0, *ESPERAS_RECONEXAO):
        if espera:
            time.sleep(espera)
        try:
            return _abrir_conexao(c)
        except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, OSError) as e:
            ultimo = e  # senha errada (SMTPAuthenticationError) não entra aqui: falha na hora
    raise ultimo


def diagnosticar_auth_detalhado() -> dict:
    """Inspeciona EHLO e mecanismos AUTH sem registrar senha ou tráfego SMTP."""
    c = config_smtp()
    host = str(c.get("smtp_host", "")).strip() or "smtp.gmail.com"
    user = str(c.get("smtp_user", "")).strip()
    pwd = str(c.get("smtp_password", ""))
    port = int(str(c.get("smtp_port", "587")).strip() or 587)
    usar_ssl = port == 465
    server = None
    resultado = {
        "host_configurado": bool(host),
        "usuario_configurado": bool(user),
        "senha_app_configurada": bool(pwd),
        "usuario_igual_remetente": bool(user) and user.lower() == str(c.get("smtp_from", "")).strip().lower(),
        "porta_configurada": port,
    }
    try:
        contexto = ssl.create_default_context()
        if usar_ssl:
            server = smtplib.SMTP_SSL(host, port, timeout=20, context=contexto)
        else:
            server = smtplib.SMTP(host, port, timeout=20)
            server.ehlo()
            if str(c.get("smtp_tls", "true")).strip().lower() in ("true", "1", "sim", "yes", "on"):
                server.starttls(context=contexto)
        code, _ = server.ehlo()
        auth = server.esmtp_features.get("auth", "")
        resultado.update({
            "ehlo_ok": code == 250,
            "auth_anunciado_pelo_servidor": bool(auth),
            "mecanismos_auth_anunciados": auth.split() if auth else [],
            "etapa": "EHLO/TLS concluídos; iniciando autenticação",
        })
        if not user or not pwd:
            resultado.update({"autenticacao_ok": False, "erro": "Usuário ou senha SMTP não configurados."})
            return resultado
        server.login(user, pwd)
        resultado.update({"autenticacao_ok": True, "etapa": "Autenticação concluída"})
    except Exception as e:
        resultado.update({
            "autenticacao_ok": False,
            "etapa": resultado.get("etapa", "abertura/TLS/EHLO"),
            "erro": f"{type(e).__name__}: {e}",
        })
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                try:
                    server.close()
                except Exception:
                    pass
    return resultado


def diagnosticar_autenticacao() -> dict:
    """Testa autenticação SMTP nas duas combinações Gmail, sem enviar mensagem."""
    c = config_smtp()
    host = str(c.get("smtp_host", "")).strip()
    user = str(c.get("smtp_user", "")).strip()
    pwd = str(c.get("smtp_password", ""))
    if not host or not user or not pwd:
        return {"ok": False, "etapa": "configuração", "detalhe": "Host, usuário ou senha SMTP não preenchido."}

    resultados = []
    contexto = ssl.create_default_context()
    for porta in (587, 465):
        server = None
        modo = "STARTTLS" if porta == 587 else "SSL"
        try:
            if porta == 465:
                server = smtplib.SMTP_SSL(host, 465, timeout=20, context=contexto)
            else:
                server = smtplib.SMTP(host, 587, timeout=20)
                server.ehlo()
                server.starttls(context=contexto)
                server.ehlo()
            server.login(user, pwd)
            code, resposta = server.noop()
            resultados.append({
                "porta": porta, "modo": modo, "ok": code == 250,
                "detalhe": f"Autenticação aceita; NOOP respondeu {code}."
            })
        except Exception as e:
            resultados.append({
                "porta": porta, "modo": modo, "ok": False,
                "detalhe": f"{type(e).__name__}: {e}"
            })
        finally:
            if server is not None:
                try:
                    server.quit()
                except Exception:
                    try:
                        server.close()
                    except Exception:
                        pass

    return {
        "ok": any(item["ok"] for item in resultados),
        "etapa": "autenticação SMTP",
        "detalhe": resultados
    }


def diagnosticar_mecanismos_auth() -> dict:
    """Testa LOGIN e PLAIN em sessões independentes, sem registrar credenciais."""
    c = config_smtp()
    host = str(c.get("smtp_host", "")).strip() or "smtp.gmail.com"
    user = str(c.get("smtp_user", "")).strip()
    pwd = str(c.get("smtp_password", ""))
    port = int(str(c.get("smtp_port", "587")).strip() or 587)
    usar_tls = str(c.get("smtp_tls", "true")).strip().lower() in ("true", "1", "sim", "yes", "on")

    if not user or not pwd:
        return {"ok": False, "erro": "Usuário ou senha SMTP não configurados."}

    resultados = []
    for mecanismo in ("LOGIN", "PLAIN"):
        server = None
        try:
            contexto = ssl.create_default_context()
            if port == 465:
                server = smtplib.SMTP_SSL(host, port, timeout=20, context=contexto)
            else:
                server = smtplib.SMTP(host, port, timeout=20)
                server.ehlo()
                if usar_tls:
                    server.starttls(context=contexto)
            code, _ = server.ehlo()
            anunciado = server.esmtp_features.get("auth", "").upper().split()
            if mecanismo not in anunciado:
                resultados.append({
                    "mecanismo": mecanismo, "ok": False,
                    "etapa": "verificação",
                    "detalhe": "Mecanismo não anunciado pelo servidor."
                })
                continue
            # smtplib.auth_LOGIN/auth_PLAIN leem estas credenciais
            # dos atributos da própria conexão. Não ativar debug SMTP:
            # isso poderia expor material de autenticação nos logs.
            server.user = user
            server.password = pwd
            code, resposta = server.auth(
                mecanismo,
                getattr(server, "auth_" + mecanismo.lower()),
                initial_response_ok=(mecanismo == "PLAIN"),
            )
            resultados.append({
                "mecanismo": mecanismo,
                "ok": code == 235,
                "codigo_smtp": code,
                "etapa": "autenticação",
                "detalhe": "Autenticação aceita." if code == 235 else "Servidor não aceitou a autenticação.",
            })
        except Exception as e:
            resultados.append({
                "mecanismo": mecanismo, "ok": False,
                "etapa": "conexão/autenticação",
                "erro": f"{type(e).__name__}: {e}",
            })
        finally:
            if server is not None:
                try:
                    server.quit()
                except Exception:
                    try:
                        server.close()
                    except Exception:
                        pass

    return {
        "ok": any(item.get("ok") for item in resultados),
        "host": host,
        "porta": port,
        "usuario_configurado": bool(user),
        "testes": resultados,
    }

def diagnosticar_tcp() -> list[dict]:
    """Testa apenas a abertura TCP até o Gmail, sem autenticar ou enviar mensagens."""
    import socket

    host = str(config_smtp().get("smtp_host", "")).strip() or "smtp.gmail.com"
    resultados = []
    for porta in (587, 465):
        try:
            with socket.create_connection((host, porta), timeout=10):
                resultados.append({
                    "porta": porta,
                    "ok": True,
                    "etapa": "TCP",
                    "detalhe": "Conexão TCP estabelecida."
                })
        except Exception as e:
            resultados.append({
                "porta": porta,
                "ok": False,
                "etapa": "TCP",
                "detalhe": f"{type(e).__name__}: {e}"
            })
    return resultados


def diagnosticar_conexao() -> list[dict]:
    """Testa conectividade e negociação TLS nas portas 587 e 465, sem autenticar ou enviar."""
    c = config_smtp()
    host = str(c.get("smtp_host", "")).strip()
    if not host:
        return [{"porta": "-", "ok": False, "etapa": "configuração", "detalhe": "Host SMTP não informado."}]

    resultados = []
    contexto = ssl.create_default_context()

    # Porta 587: SMTP simples seguido de STARTTLS.
    server = None
    try:
        server = smtplib.SMTP(host, 587, timeout=12)
        server.ehlo()
        code, resposta = server.starttls(context=contexto)
        server.ehlo()
        resultados.append({
            "porta": 587, "ok": code == 220, "etapa": "STARTTLS",
            "detalhe": f"TLS negociado (resposta {code})."
        })
    except Exception as e:
        resultados.append({
            "porta": 587, "ok": False, "etapa": "conexão/STARTTLS",
            "detalhe": f"{type(e).__name__}: {e}"
        })
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                pass

    # Porta 465: SSL desde o início.
    server_ssl = None
    try:
        server_ssl = smtplib.SMTP_SSL(
            host, 465, timeout=12, context=contexto
        )
        code, resposta = server_ssl.noop()
        resultados.append({
            "porta": 465, "ok": code == 250, "etapa": "SSL",
            "detalhe": f"Conexão SSL estabelecida (resposta {code})."
        })
    except Exception as e:
        resultados.append({
            "porta": 465, "ok": False, "etapa": "conexão SSL",
            "detalhe": f"{type(e).__name__}: {e}"
        })
    finally:
        if server_ssl is not None:
            try:
                server_ssl.quit()
            except Exception:
                pass

    return resultados


def enviar_email(
    destinatario: str,
    assunto: str,
    corpo_html: str,
    reply_to: str | None = None,
    destinatarios_adicionais: list[str] | None = None,
    anexos: list[tuple[str, bytes, str]] | None = None,
    corpo_texto: str | None = None,
    imagens_inline: list[tuple[str, bytes, str]] | None = None,
    copia_fixa: bool = True,
    copias: list[str] | None = None,
) -> tuple[bool, str]:
    """Envia HTML para a operação e sempre inclui materiais@loggi.com no CC e no envelope SMTP.

    `copias`: endereços extras em CC visível (ex.: responsáveis internos).

    `anexos`: lista opcional de (nome_arquivo, conteúdo, mime) — ex.: imagens de um chamado.
    `corpo_texto`: versão em texto puro (clientes que não mostram HTML).
    `imagens_inline`: (content_id, conteúdo, mime) usadas no HTML como src="cid:content_id"
    — ex.: a logo da Loggi, que aparece mesmo com imagens externas bloqueadas.
    """
    destinatario = (destinatario or "").strip()
    if not destinatario:
        return False, "Destinatário vazio."
    c = config_smtp()
    if not smtp_configurado():
        return False, "SMTP não configurado. Preencha em Configurações."

    remetente = str(c.get("smtp_from", "")).strip() or str(c.get("smtp_user", "")).strip()
    msg = MIMEMultipart("alternative")
    msg["Subject"] = assunto
    # O remetente configurado pode vir como "Nome <email>": separa nome e endereço.
    # Sem nome configurado, aparece "Portal Leves · Loggi" na caixa de entrada.
    nome_rem, end_rem = parseaddr(remetente)
    remetente = end_rem or remetente  # endereço puro para o envelope SMTP
    msg["From"] = formataddr((nome_rem or "Portal Leves · Loggi", remetente))
    msg["To"] = destinatario
    cc = ([EMAIL_COPIA_FIXA] if copia_fixa else []) + [
        str(e).strip() for e in (copias or []) if str(e).strip()
    ]
    cc = [e for e in dict.fromkeys(cc) if e.lower() != destinatario.lower()]
    adicionais = list(dict.fromkeys(
        str(email).strip()
        for email in (destinatarios_adicionais or [])
        if str(email).strip() and str(email).strip().lower() != destinatario.lower()
        and str(email).strip().lower() not in {x.lower() for x in cc}
    ))
    if adicionais:
        # Os demais contatos da operação ficam em cópia oculta para não expor endereços.
        msg["Bcc"] = ", ".join(adicionais)
    if cc:
        msg["Cc"] = ", ".join(cc)
    if reply_to:
        msg["Reply-To"] = reply_to
    if corpo_texto:
        msg.attach(MIMEText(corpo_texto, "plain", "utf-8"))
    msg.attach(MIMEText(corpo_html, "html", "utf-8"))
    if imagens_inline:
        from email.mime.image import MIMEImage

        corpo_alt = msg
        msg = MIMEMultipart("related")
        for cab in ("Subject", "From", "To", "Bcc", "Cc", "Reply-To"):
            if corpo_alt[cab]:
                msg[cab] = corpo_alt[cab]
                del corpo_alt[cab]
        msg.attach(corpo_alt)
        for cid, conteudo, mime in imagens_inline:
            img = MIMEImage(conteudo, _subtype=(mime.split("/")[-1] if mime else "png"))
            img.add_header("Content-ID", f"<{cid}>")
            img.add_header("Content-Disposition", "inline", filename=f"{cid}.png")
            msg.attach(img)
    if anexos:
        from email.mime.application import MIMEApplication

        corpo_alt = msg
        msg = MIMEMultipart("mixed")
        for cab in ("Subject", "From", "To", "Bcc", "Cc", "Reply-To"):
            if corpo_alt[cab]:
                msg[cab] = corpo_alt[cab]
                del corpo_alt[cab]
        msg.attach(corpo_alt)
        for nome_arq, conteudo, mime in anexos:
            parte = MIMEApplication(conteudo, _subtype=(mime.split("/")[-1] if mime else "octet-stream"))
            parte.replace_header("Content-Type", mime or "application/octet-stream")
            parte.add_header("Content-Disposition", "attachment", filename=nome_arq)
            msg.attach(parte)

    # O CC precisa estar também na lista de destinatários do SMTP.
    destinatarios_smtp = [destinatario]
    for email in adicionais:
        if email.lower() not in [d.lower() for d in destinatarios_smtp]:
            destinatarios_smtp.append(email)
    for email in cc:
        if email.lower() not in [d.lower() for d in destinatarios_smtp]:
            destinatarios_smtp.append(email)

    if _SESSAO["ativa"]:
        return _enviar_na_sessao(c, remetente, destinatarios_smtp, msg, destinatario, cc)

    server = None
    etapa = "abertura da conexão/autenticação SMTP"
    try:
        server = _conexao_com_retentativa(c)
        etapa = "envio da mensagem (MAIL FROM/RCPT TO/DATA)"
        resultado = server.sendmail(remetente, destinatarios_smtp, msg.as_string())
        etapa = "encerramento da sessão SMTP"
        server.quit()
        if resultado:
            return False, f"SMTP não aceitou todos os destinatários: {resultado}"
        return True, (f"E-mail enviado para {destinatario}, com cópia para {', '.join(cc)}."
                      if cc else f"E-mail enviado para {destinatario}.")
    except Exception as e:
        if server is not None:
            try:
                server.close()
            except Exception:
                pass
        return False, f"Falha na etapa '{etapa}' para {destinatario}: {type(e).__name__}: {e}"


def _enviar_na_sessao(c, remetente, destinatarios_smtp, msg, destinatario, cc) -> tuple[bool, str]:
    """Envio dentro de `sessao_smtp()`: reaproveita a conexão e reconecta se cair."""
    texto = msg.as_string()
    ultimo_erro, etapa = None, "abertura da conexão/autenticação SMTP"
    for tentativa in range(2):
        try:
            if _SESSAO["server"] is None or _SESSAO["enviadas"] >= MSGS_POR_CONEXAO:
                _fechar_sessao()
                etapa = "abertura da conexão/autenticação SMTP"
                _SESSAO["server"] = _conexao_com_retentativa(c)
            etapa = "envio da mensagem (MAIL FROM/RCPT TO/DATA)"
            resultado = _SESSAO["server"].sendmail(remetente, destinatarios_smtp, texto)
            _SESSAO["enviadas"] += 1
            if resultado:
                return False, f"SMTP não aceitou todos os destinatários: {resultado}"
            return True, (f"E-mail enviado para {destinatario}, com cópia para {', '.join(cc)}."
                          if cc else f"E-mail enviado para {destinatario}.")
        except smtplib.SMTPRecipientsRefused as e:
            return False, f"Falha na etapa '{etapa}' para {destinatario}: {type(e).__name__}: {e}"
        except Exception as e:  # conexão caiu: abre outra e tenta mais uma vez
            ultimo_erro = e
            _fechar_sessao()
    return False, f"Falha na etapa '{etapa}' para {destinatario}: {type(ultimo_erro).__name__}: {ultimo_erro}"


def email_suporte() -> str:
    return str(config_smtp().get("email_suporte", "")).strip()


def _logo_loggi() -> bytes | None:
    import os
    caminho = os.path.join(os.path.dirname(os.path.abspath(__file__)), "image_logo_loggi_azul.png")
    if not os.path.exists(caminho):
        return None
    with open(caminho, "rb") as f:
        return f.read()


def corpo_duvida(nome: str, email_remetente: str, mensagem: str, chamado: str, aberto_em: str,
                 base: str = "", origem: str = "", anexos_nomes: list[str] | None = None,
                 logo_src: str = "cid:logo_loggi", assunto: str = "") -> tuple[str, str]:
    """HTML (e texto puro) do chamado aberto pelo portal. Estilos inline, em tabelas,
    para ficar igual no Gmail e no Outlook."""
    azul, texto, texto2, linha = "#006aff", "#14213d", "#66728a", "#e3e9f2"
    fonte = "Montserrat,Segoe UI,Arial,Helvetica,sans-serif"
    nome_ex = _escape(nome or "(sem nome)")
    email_ex = _escape(email_remetente)
    anexos_nomes = anexos_nomes or []
    # Botão "Responder ao Leve": o Gmail ignora o Reply-To em e-mails enviados pela própria
    # conta (materiais@ é alias), então o mailto já abre com o Leve em Para e Materiais em Cc.
    from urllib.parse import quote
    assunto_resp = assunto if assunto.lower().startswith("re:") else f"Re: {assunto}" if assunto else f"Re: Chamado {chamado}"
    mailto_resp = (f"mailto:{quote(email_remetente.strip(), safe='@')}"
                   f"?cc={quote(EMAIL_COPIA_FIXA, safe='@')}&subject={quote(assunto_resp, safe='')}")
    botao_resp = (f'<tr><td style="padding:20px 32px 0"><a href="{_escape(mailto_resp)}" '
                  f'style="display:inline-block;background:{azul};color:#ffffff;text-decoration:none;font-size:14px;'
                  f'font-weight:700;border-radius:10px;padding:11px 20px">&#9993;&#65039; Responder ao Leve</a>'
                  f'<div style="font-size:12px;color:{texto2};margin-top:6px">Abre a resposta já com o e-mail do Leve e o de Materiais.</div></td></tr>')

    def linha_info(rotulo: str, valor: str) -> str:
        return (f'<tr><td style="padding:9px 0;border-bottom:1px solid {linha};font-size:11px;font-weight:700;'
                f'color:#8a96aa;text-transform:uppercase;letter-spacing:.06em;width:120px;vertical-align:top">{rotulo}</td>'
                f'<td style="padding:9px 0;border-bottom:1px solid {linha};font-size:14px;font-weight:600;color:{texto}">{valor}</td></tr>')

    infos = [("Operação", nome_ex),
             ("E-mail", f'<a href="mailto:{email_ex}" style="color:{azul};text-decoration:none">{email_ex}</a>')]
    if base:
        infos.append(("Base", f'<span style="background:#eaf3ff;color:{azul};border-radius:999px;padding:3px 10px;'
                              f'font-size:12px;font-weight:700">{_escape(base)}</span>'))
    else:
        infos.append(("Base", '<span style="background:#fff4d6;color:#9a6700;border-radius:999px;padding:3px 10px;'
                              'font-size:12px;font-weight:700">Não identificada</span>'))
    if origem:
        infos.append(("Aberto pela", _escape(origem)))
    infos.append(("Aberto em", _escape(aberto_em)))

    anexos_html = ""
    if anexos_nomes:
        chips = "".join(
            f'<span style="display:inline-block;background:#f1f5fb;border:1px solid {linha};border-radius:8px;'
            f'padding:5px 10px;margin:0 6px 6px 0;font-size:12px;color:{texto};font-weight:600">&#128206; {_escape(n)}</span>'
            for n in anexos_nomes)
        anexos_html = (f'<div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em;'
                       f'margin:22px 0 8px">Anexos ({len(anexos_nomes)})</div>{chips}')

    html = f"""<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;padding:0;background:#f3f6fa">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6fa;padding:28px 12px;font-family:{fonte}">
<tr><td align="center">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid {linha}">
  <tr><td style="height:6px;background:{azul};background-image:linear-gradient(90deg,#00baff,#006aff);font-size:0;line-height:0">&nbsp;</td></tr>
  <tr><td style="padding:26px 32px 8px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="vertical-align:middle"><img src="{logo_src}" alt="Loggi" height="30" style="display:block;height:30px;border:0"></td>
      <td align="right" style="vertical-align:middle;font-size:11px;font-weight:700;color:#8a96aa;letter-spacing:.08em;text-transform:uppercase">Portal Leves · Suporte</td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:18px 32px 4px">
    <span style="display:inline-block;background:#eaf3ff;color:{azul};border-radius:999px;padding:5px 12px;font-size:11px;font-weight:800;letter-spacing:.06em;text-transform:uppercase">Novo chamado</span>
    <div style="font-size:24px;font-weight:800;color:{texto};margin:12px 0 4px;letter-spacing:-.3px">Chamado {chamado}</div>
    <div style="font-size:14px;color:{texto2}">Dúvida enviada pelo Portal Leves. Use o botão <b>Responder ao Leve</b> para falar direto com o solicitante.</div>
  </td></tr>
  <tr><td style="padding:18px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(linha_info(r, v) for r, v in infos)}</table>
  </td></tr>
  {botao_resp}
  <tr><td style="padding:22px 32px 0">
    <div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em;margin-bottom:8px">Mensagem</div>
    <div style="background:#f7f9fc;border:1px solid {linha};border-left:4px solid {azul};border-radius:10px;padding:14px 16px;font-size:14px;line-height:1.6;color:{texto};white-space:pre-wrap">{_escape(mensagem)}</div>
    {anexos_html}
  </td></tr>
  <tr><td style="padding:28px 32px 26px">
    <div style="border-top:1px solid {linha};padding-top:14px;font-size:11px;color:#97a2b4;line-height:1.6">
      Mensagem automática do Portal Leves · Loggi.
    </div>
  </td></tr>
</table>
</td></tr></table></body></html>"""

    texto_puro = "\n".join([
        f"Chamado {chamado} — Portal Leves", "",
        f"Operação: {nome or '(sem nome)'}", f"E-mail: {email_remetente}",
        f"Base: {base or 'não identificada'}", *([f"Aberto pela: {origem}"] if origem else []),
        f"Aberto em: {aberto_em}", "", "Mensagem:", mensagem, "",
        *([f"Anexos: {', '.join(anexos_nomes)}", ""] if anexos_nomes else []),
        f"Responder ao Leve: {email_remetente} (cc {EMAIL_COPIA_FIXA}). Prazo: até 24h úteis.",
    ])
    return html, texto_puro


def corpo_confirmacao(nome: str, mensagem: str, chamado: str, aberto_em: str,
                      anexos_nomes: list[str] | None = None,
                      logo_src: str = "cid:logo_loggi") -> tuple[str, str]:
    """E-mail para quem abriu o chamado: confirma o recebimento, o número e o prazo."""
    azul, texto, texto2, linha = "#006aff", "#14213d", "#66728a", "#e3e9f2"
    fonte = "Montserrat,Segoe UI,Arial,Helvetica,sans-serif"
    # Nome de pessoa: "Olá, Camile!"; nome de base ("Leve - RS Ijui ..."): só "Olá!".
    nome_l = (nome or "").strip()
    primeiro = nome_l.split()[0].capitalize() if nome_l and not nome_l.lower().startswith("leve") else ""
    saud = f"Olá, {_escape(primeiro)}!" if primeiro else "Olá!"
    anexos_nomes = anexos_nomes or []
    anexos_txt = (f'<div style="font-size:12px;color:{texto2};margin-top:8px">&#128206; {len(anexos_nomes)} '
                  f'imagem(ns) anexada(s)</div>') if anexos_nomes else ""
    html = f"""<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;padding:0;background:#f3f6fa">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6fa;padding:28px 12px;font-family:{fonte}">
<tr><td align="center">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid {linha}">
  <tr><td style="height:6px;background:{azul};background-image:linear-gradient(90deg,#00baff,#006aff);font-size:0;line-height:0">&nbsp;</td></tr>
  <tr><td style="padding:26px 32px 8px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="vertical-align:middle"><img src="{logo_src}" alt="Loggi" height="30" style="display:block;height:30px;border:0"></td>
      <td align="right" style="vertical-align:middle;font-size:11px;font-weight:700;color:#8a96aa;letter-spacing:.08em;text-transform:uppercase">Portal Leves · Suporte</td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:18px 32px 0">
    <span style="display:inline-block;background:#e5f6ec;color:#0f8a4b;border-radius:999px;padding:5px 12px;font-size:11px;font-weight:800;letter-spacing:.06em;text-transform:uppercase">Chamado recebido</span>
    <div style="font-size:24px;font-weight:800;color:{texto};margin:12px 0 6px;letter-spacing:-.3px">{saud}</div>
    <div style="font-size:14px;line-height:1.6;color:{texto2}">Recebemos a sua mensagem pelo Portal Leves e o time de Materiais da Loggi já foi avisado.
      Vamos responder por e-mail <b style="color:{texto}">em até 24 horas, somente em dias úteis</b>.</div>
  </td></tr>
  <tr><td style="padding:22px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eaf3ff;border-radius:12px"><tr>
      <td style="padding:16px 20px">
        <div style="font-size:11px;font-weight:700;color:#5b7bb0;text-transform:uppercase;letter-spacing:.06em">Número do chamado</div>
        <div style="font-size:26px;font-weight:800;color:{azul};margin-top:2px">{chamado}</div>
      </td>
      <td align="right" style="padding:16px 20px;font-size:12px;color:{texto2}">Aberto em<br><b style="color:{texto};font-size:13px">{_escape(aberto_em)}</b></td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:22px 32px 0">
    <div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em;margin-bottom:8px">Sua mensagem</div>
    <div style="background:#f7f9fc;border:1px solid {linha};border-left:4px solid {azul};border-radius:10px;padding:14px 16px;font-size:14px;line-height:1.6;color:{texto};white-space:pre-wrap">{_escape(mensagem)}</div>
    {anexos_txt}
  </td></tr>
  <tr><td style="padding:22px 32px 26px">
    <div style="border-top:1px solid {linha};padding-top:14px;font-size:12px;color:{texto2};line-height:1.6">
      Guarde o número <b style="color:{texto}">{chamado}</b> para acompanhar. Se precisar complementar, é só responder este e-mail.<br>
      <span style="color:#97a2b4">Portal Leves · Loggi</span>
    </div>
  </td></tr>
</table>
</td></tr></table></body></html>"""
    texto_puro = "\n".join([
        saud.replace("&amp;", "&"), "",
        "Recebemos a sua mensagem pelo Portal Leves. Vamos responder por e-mail em até 24 horas, somente em dias úteis.",
        "", f"Número do chamado: {chamado}", f"Aberto em: {aberto_em}", "", "Sua mensagem:", mensagem, "",
        "Se precisar complementar, é só responder este e-mail.", "Portal Leves · Loggi",
    ])
    return html, texto_puro


def enviar_confirmacao(email_destino: str, nome: str, mensagem: str, chamado: str, aberto_em: str,
                       anexos_nomes: list[str] | None = None) -> tuple[bool, str]:
    """Confirmação para o solicitante (sem cópia para materiais@; respostas caem no remetente)."""
    logo = _logo_loggi()
    html, texto = corpo_confirmacao(nome, mensagem, chamado, aberto_em, anexos_nomes,
                                    logo_src="cid:logo_loggi" if logo else "")
    return enviar_email(email_destino, f"Recebemos seu chamado {chamado} · Portal Leves", html,
                        corpo_texto=texto, copia_fixa=False,
                        imagens_inline=[("logo_loggi", logo, "image/png")] if logo else None)


def enviar_duvida(nome: str, email_remetente: str, mensagem: str,
                  anexos: list[tuple[str, bytes, str]] | None = None,
                  base: str = "", origem: str = "", copias: list[str] | None = None) -> tuple[bool, str]:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    nome = (nome or "").strip()
    email_remetente = (email_remetente or "").strip()
    mensagem = (mensagem or "").strip()
    if not mensagem:
        return False, "Escreva sua mensagem."
    if not email_remetente or "@" not in email_remetente:
        return False, "Informe um e-mail válido para contato."
    destino = email_suporte()
    if not destino:
        return False, "Canal de dúvidas indisponível (suporte não configurado)."
    if not smtp_configurado():
        return False, "Envio indisponível no momento. Tente mais tarde."

    import data_extraction

    agora = datetime.now(ZoneInfo("America/Sao_Paulo"))
    aberto_em = f"{agora:%d/%m/%Y às %H:%M}"
    logo = _logo_loggi()
    nomes_anexos = [a[0] for a in (anexos or [])]

    def _enviar(chamado: str) -> tuple[bool, str]:
        # A busca do Gmail não diferencia maiúsculas: o filtro "[Dúvida Portal LEVES]" segue valendo.
        if str(origem).startswith("Contestação"):
            assunto = (f"[Contestação Portal Leves] Chamado {chamado} · {nome or email_remetente}"
                       + (f" ({base})" if base else "") + f" · {origem.split('·', 1)[-1].strip()}")
        else:
            assunto = (f"[Dúvida Portal Leves] Chamado {chamado} · {nome or email_remetente}"
                       + (f" ({base})" if base else ""))
        html, texto = corpo_duvida(
            nome, email_remetente, mensagem, chamado, aberto_em,
            base=base, origem=origem, anexos_nomes=nomes_anexos,
            logo_src="cid:logo_loggi" if logo else "", assunto=assunto,
        )
        # "Responder" no Gmail já vem com o Leve e a caixa de Materiais (sem precisar adicionar).
        responder_para = ", ".join(dict.fromkeys(
            e for e in (email_remetente.strip(), EMAIL_COPIA_FIXA) if e))
        return enviar_email(destino, assunto, html, reply_to=responder_para, anexos=anexos,
                            corpo_texto=texto, copias=copias,
                            imagens_inline=[("logo_loggi", logo, "image/png")] if logo else None)

    registro = {"data": f"{agora:%Y-%m-%d %H:%M:%S}", "nome": nome, "email": email_remetente,
                "base": base, "origem": origem, "mensagem": mensagem[:2000],
                "anexos": ", ".join(nomes_anexos)}
    ok, msg, chamado = data_extraction.registrar_chamado(registro, _enviar)
    if not ok:
        return False, msg
    # Confirmação para quem abriu: se falhar, o chamado já está aberto e registrado.
    try:
        enviar_confirmacao(email_remetente, nome, mensagem, chamado, aberto_em, nomes_anexos)
    except Exception:  # noqa: BLE001
        pass
    return True, chamado


def _escape(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _fmt(n) -> str:
    return f"{int(n):,}".replace(",", ".")


def _brl(v) -> str:
    return "R$ " + f"{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _tabela_itens(itens: list[dict], qtd_key: str, rot_qtd: str, precos: dict | None) -> tuple[str, float]:
    usa_valor = bool(precos) and any((precos or {}).get(str(it["tipo"]).upper(), 0) > 0 for it in itens)
    linhas, valor_total, total_qtd = "", 0.0, 0
    for it in itens:
        q = int(it[qtd_key])
        total_qtd += q
        col_val = ""
        if usa_valor:
            v = q * float((precos or {}).get(str(it["tipo"]).upper(), 0))
            valor_total += v
            col_val = f"<td style='padding:8px 12px;border:1px solid #d9d9d9;text-align:center'>{_brl(v)}</td>"
        linhas += (f"<tr><td style='padding:8px 12px;border:1px solid #d9d9d9;text-align:center'>{it['tipo'].title()}</td>"
                   f"<td style='padding:8px 12px;border:1px solid #d9d9d9;text-align:center'>{_fmt(q)}</td>{col_val}</tr>")
    th_val = "<th style='padding:9px 12px;border:1px solid #0057d9;text-align:center;background:#0067fc;color:#ffffff'>Valor</th>" if usa_valor else ""
    td_val_total = (f"<td style='padding:9px 12px;border:1px solid #d9d9d9;font-weight:700;text-align:center'>{_brl(valor_total)}</td>" if usa_valor else "")
    cabecalho = (f"<tr style='background:#0067fc;color:#ffffff'>"
                 f"<th style='padding:9px 12px;border:1px solid #0057d9;text-align:center;color:#ffffff'>Tipo de insumo</th>"
                 f"<th style='padding:9px 12px;border:1px solid #0057d9;text-align:center;color:#ffffff'>{rot_qtd}</th>{th_val}</tr>")
    rodape = (f"<tr><td style='padding:9px 12px;border:1px solid #d9d9d9;font-weight:700;text-align:center'>Total</td>"
              f"<td style='padding:9px 12px;border:1px solid #d9d9d9;font-weight:700;text-align:center'>{_fmt(total_qtd)}</td>{td_val_total}</tr>")
    html = f"<table style='border-collapse:collapse;width:100%;max-width:770px;margin:16px auto;text-align:center;border:1px solid #d9d9d9'>{cabecalho}{linhas}{rodape}</table>"
    return html, valor_total


def _tabela_resumo_devolucao(itens: list[dict], precos: dict | None = None) -> tuple[str, float]:
    """Tabela visual com volumes enviados, devolvidos, pendentes e valores."""
    precos_norm = {str(k).strip().upper(): float(v or 0) for k, v in (precos or {}).items()}
    linhas = []
    total_enviado = total_devolvido = total_pendente = 0
    total_valor = 0.0
    for it in itens:
        tipo = str(it.get("tipo", "")).strip().upper()
        enviado = int(it.get("enviado", 0) or 0)
        devolvido = int(it.get("devolvido", 0) or 0)
        pendente = int(it.get("pendente", 0) or 0)
        unitario = precos_norm.get(tipo, 0.0)
        valor = pendente * unitario
        total_enviado += enviado
        total_devolvido += devolvido
        total_pendente += pendente
        total_valor += valor
        linhas.append(
            "<tr>"
            f"<td style='padding:10px;border:1px solid #d9e2f0;font-weight:bold'>{_escape(tipo.title())}</td>"
            f"<td style='padding:10px;border:1px solid #d9e2f0;text-align:center'>{_fmt(enviado)}</td>"
            f"<td style='padding:10px;border:1px solid #d9e2f0;text-align:center'>{_fmt(devolvido)}</td>"
            f"<td style='padding:10px;border:1px solid #d9e2f0;text-align:center;color:#d93025;font-weight:bold'>{_fmt(pendente)}</td>"
            f"<td style='padding:10px;border:1px solid #d9e2f0;text-align:center'>{_brl(unitario)}</td>"
            f"<td style='padding:10px;border:1px solid #d9e2f0;text-align:center;font-weight:bold'>{_brl(valor)}</td></tr>"
        )
    linhas.append(
        "<tr style='background:#f2f7ff;font-weight:bold'>"
        "<td style='padding:10px;border:1px solid #d9e2f0'>TOTAL</td>"
        f"<td style='padding:10px;border:1px solid #d9e2f0;text-align:center'>{_fmt(total_enviado)}</td>"
        f"<td style='padding:10px;border:1px solid #d9e2f0;text-align:center'>{_fmt(total_devolvido)}</td>"
        f"<td style='padding:10px;border:1px solid #d9e2f0;text-align:center;color:#d93025'>{_fmt(total_pendente)}</td>"
        "<td style='padding:10px;border:1px solid #d9e2f0'></td>"
        f"<td style='padding:10px;border:1px solid #d9e2f0;text-align:center'>{_brl(total_valor)}</td></tr>"
    )
    headers = ["Insumo", "Enviados", "Devolvidos", "Pendentes", "Valor unit.", "Total pendente"]
    th = "".join(f"<th style='padding:11px 7px;border:1px solid #008bd2;background:#00baff;color:#fff;text-align:center'>{h}</th>" for h in headers)
    html = "<div style='width:100%;text-align:center;margin:20px 0'><table role='presentation' align='center' cellpadding='0' cellspacing='0' style='border-collapse:collapse;width:96%;margin:0 auto;font-family:Montserrat,Arial,sans-serif;font-size:13px'><thead><tr>" + th + "</tr></thead><tbody>" + "".join(linhas) + "</tbody></table></div>"
    return html, total_valor


def corpo_pendencia(
    operacao: str, itens: list[dict], total: int, precos: dict | None = None,
    competencia_label: str | None = None, prazo: str | None = None,
    logo_src: str = "cid:logo_loggi", link_contestar: str | None = None,
) -> str:
    """E-mail de pendências no mesmo visual dos chamados: cartão branco, faixa
    azul, logo da Loggi, quadro por insumo e botão para registrar a devolução."""
    azul, texto, texto2, linha = "#006aff", "#14213d", "#66728a", "#e3e9f2"
    fonte = "Montserrat,Segoe UI,Arial,Helvetica,sans-serif"
    precos_norm = {str(k).strip().upper(): float(v or 0) for k, v in (precos or {}).items()}
    competencia = _escape(competencia_label or "mês selecionado")
    link_portal = "https://levesloggiapp-1.streamlit.app/"

    th = (f"font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em;"
          f"padding:10px 8px;border-bottom:1px solid {linha}")
    td = f"padding:12px 8px;border-bottom:1px solid {linha};font-size:14px;color:{texto};text-align:center"
    linhas, tot_env, tot_dev, tot_pen, tot_val = "", 0, 0, 0, 0.0
    ordem = {"SACA": 0, "GAYLORD": 1, "PALLET": 2}
    for it in sorted(itens, key=lambda i: ordem.get(str(i.get("tipo", "")).strip().upper(), 9)):
        tipo = str(it.get("tipo", "")).strip().upper()
        env, dev, pen = int(it.get("enviado", 0) or 0), int(it.get("devolvido", 0) or 0), int(it.get("pendente", 0) or 0)
        val = pen * precos_norm.get(tipo, 0.0)
        tot_env, tot_dev, tot_pen, tot_val = tot_env + env, tot_dev + dev, tot_pen + pen, tot_val + val
        linhas += (f'<tr><td style="{td};text-align:left"><span style="background:#eaf3ff;color:{azul};border-radius:999px;'
                   f'padding:4px 10px;font-size:12px;font-weight:700">{_escape(tipo)}</span></td>'
                   f'<td style="{td}">{_fmt(env)}</td><td style="{td}">{_fmt(dev)}</td>'
                   f'<td style="{td};color:#b42318;font-weight:800">{_fmt(pen)}</td>'
                   f'<td style="{td};font-weight:700">{_brl(val)}</td></tr>')
    linhas += (f'<tr><td style="{td};text-align:left;font-weight:800;border-bottom:0">Total</td>'
               f'<td style="{td};font-weight:800;border-bottom:0">{_fmt(tot_env)}</td>'
               f'<td style="{td};font-weight:800;border-bottom:0">{_fmt(tot_dev)}</td>'
               f'<td style="{td};font-weight:800;color:#b42318;border-bottom:0">{_fmt(tot_pen)}</td>'
               f'<td style="{td};font-weight:800;border-bottom:0">{_brl(tot_val)}</td></tr>')
    prazo_html = (f'<span style="display:inline-block;background:#fff4d6;color:#9a6700;border-radius:999px;padding:5px 12px;'
                  f'font-size:12px;font-weight:700;margin-left:6px">Prazo para devolver: {_escape(prazo)}</span>') if prazo else ""

    return f"""<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;padding:0;background:#f3f6fa">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6fa;padding:28px 12px;font-family:{fonte}">
<tr><td align="center">
<table role="presentation" width="640" cellpadding="0" cellspacing="0" style="max-width:640px;width:100%;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid {linha}">
  <tr><td style="height:6px;background:{azul};background-image:linear-gradient(90deg,#00baff,#006aff);font-size:0;line-height:0">&nbsp;</td></tr>
  <tr><td style="padding:26px 32px 8px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="vertical-align:middle"><img src="{logo_src}" alt="Loggi" height="30" style="display:block;height:30px;border:0"></td>
      <td align="right" style="vertical-align:middle;font-size:11px;font-weight:700;color:#8a96aa;letter-spacing:.08em;text-transform:uppercase">Portal Leves · Materiais</td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:18px 32px 4px">
    <span style="display:inline-block;background:#fdecec;color:#b42318;border-radius:999px;padding:5px 12px;font-size:11px;font-weight:800;letter-spacing:.06em;text-transform:uppercase">Pendência de devolução</span>{prazo_html}
    <div style="font-size:22px;font-weight:800;color:{texto};margin:14px 0 6px;letter-spacing:-.3px">Olá, {_escape(operacao)}</div>
    <div style="font-size:14px;line-height:1.65;color:{texto2}">Consolidamos os insumos da Loggi (sacas, gaylords e pallets) enviados à sua operação
      na competência <b style="color:{texto}">{competencia}</b> e o que já foi devolvido. Ainda há itens pendentes de devolução:</div>
  </td></tr>
  <tr><td style="padding:18px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid {linha};border-radius:12px;border-collapse:separate">
      <tr><th style="{th};text-align:left">Insumo</th><th style="{th}">Enviados</th><th style="{th}">Devolvidos</th>
          <th style="{th}">Pendentes</th><th style="{th}">Valor</th></tr>
      {linhas}
    </table>
  </td></tr>
  <tr><td style="padding:16px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fff5f4;border-radius:12px"><tr>
      <td style="padding:14px 18px;font-size:13px;color:#7a271a">Valor total pendente de devolução</td>
      <td align="right" style="padding:14px 18px;font-size:20px;font-weight:800;color:#b42318">{_brl(tot_val)}</td>
    </tr></table>
  </td></tr>
  {AVISO_FOTO_HTML}
  <tr><td align="center" style="padding:24px 32px 6px">
    <a href="{link_portal}" style="display:inline-block;background:{azul};color:#ffffff;text-decoration:none;font-weight:700;font-size:14px;padding:13px 26px;border-radius:10px">Registrar devolução no portal</a>
    {('<a href="' + link_contestar + '" style="display:inline-block;margin-left:8px;background:#ffffff;color:' + azul + ';border:1.5px solid ' + azul + ';text-decoration:none;font-weight:700;font-size:14px;padding:11.5px 24px;border-radius:10px">Contestar valores</a>') if link_contestar else ''}
  </td></tr>
  <tr><td style="padding:16px 32px 0;font-size:13px;line-height:1.65;color:{texto2}">
    Regularize a devolução o quanto antes para evitar descontos. Se os números não baterem com o que você tem na base,
    {'clique em <b>Contestar valores</b> e explique o que não confere: a contestação vai direto para o time de Materiais, que ajusta antes do desconto.' if link_contestar else 'responda este e-mail ou abra um chamado no portal que ajustamos antes do desconto.'}
  </td></tr>
  <tr><td style="padding:22px 32px 26px">
    <div style="border-top:1px solid {linha};padding-top:14px;font-size:11px;color:#97a2b4;line-height:1.6">
      Comunicado automático do Portal Leves · Loggi.
    </div>
  </td></tr>
</table>
</td></tr></table></body></html>"""


def enviar_pendencia(
    destinatario: str, operacao: str, itens: list[dict], total: int,
    precos: dict | None = None, competencia_label: str | None = None,
    destinatarios_adicionais: list[str] | None = None, prazo: str | None = None,
    competencia: str | None = None,
) -> tuple[bool, str]:
    logo = _logo_loggi()
    # Link que abre o portal direto no formulário de contestação daquele mês.
    link_contestar = f"{PORTAL_URL}?contestar={competencia}" if competencia else None
    corpo = corpo_pendencia(operacao, itens, total, precos, competencia_label, prazo,
                            logo_src="cid:logo_loggi" if logo else LOGO_URL, link_contestar=link_contestar)
    texto = "\n".join(
        [f"Olá, {operacao}.", "",
         f"Pendência de devolução de insumos — competência {competencia_label or ''}"
         + (f" (prazo {prazo})" if prazo else "") + ":"]
        + [f"- {str(i.get('tipo', '')).title()}: {_fmt(i.get('pendente', 0))} pendente(s)" for i in itens]
        + ["", AVISO_FOTO_TXT, "Registre a devolução no portal: https://levesloggiapp-1.streamlit.app/",
           (f"Se os números não baterem, conteste aqui: {link_contestar}" if link_contestar
            else "Se os números não baterem, responda este e-mail."), "Portal Leves · Loggi"])
    # Assunto curto: sigla, competência e prazo (o nome completo da operação vai no corpo).
    import re as _re
    m = _re.search(r"\(([^()]+)\)\s*$", str(operacao))
    sigla = m.group(1) if m else str(operacao)
    assunto = "Pendência de devolução · " + " · ".join(
        x for x in [sigla, competencia_label, f"prazo {prazo}" if prazo else ""] if x) + " | Portal Leves"
    return enviar_email(
        destinatario,
        assunto,
        corpo,
        destinatarios_adicionais=destinatarios_adicionais,
        corpo_texto=texto,
        imagens_inline=[("logo_loggi", logo, "image/png")] if logo else None,
        copias=COPIAS_PENDENCIA,
    )


def corpo_alerta_devolucao(operacao: str, sigla: str, n_devolucoes: int, dias: int | None,
                           ultima: str, pendentes: dict, logo_src: str = "cid:logo_loggi",
                           competencia: str = "", prazo: str = "", valor: float | None = None) -> str:
    """Alerta individual para uma base que parou (ou nunca começou) de devolver."""
    azul, texto, texto2, linha = "#006aff", "#14213d", "#66728a", "#e3e9f2"
    fonte = "Montserrat,Segoe UI,Arial,Helvetica,sans-serif"
    if n_devolucoes == 0:
        selo, frase = "Nenhuma devolução registrada", "notamos que ainda <b style='color:#14213d'>não há nenhuma devolução registrada</b> no portal para a sua operação."
    else:
        selo = f"{dias} dias sem devolução"
        frase = (f"notamos que a sua operação está há <b style='color:#14213d'>{dias} dias sem registrar devolução</b> "
                 f"(a última foi em {_escape(ultima)}).")
    ordem = [("SACA", "Sacas"), ("GAYLORD", "Gaylords"), ("PALLET", "Pallets")]
    total = sum(int(pendentes.get(t, 0)) for t, _ in ordem)
    blocos = "".join(
        f'<td align="center" style="padding:14px 8px;border-right:{"1px solid " + linha if i < 2 else "0"}">'
        f'<div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em">{n}</div>'
        f'<div style="font-size:24px;font-weight:800;color:#b42318;margin-top:4px">{_fmt(pendentes.get(t, 0))}</div></td>'
        for i, (t, n) in enumerate(ordem))
    return f"""<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;padding:0;background:#f3f6fa">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6fa;padding:28px 12px;font-family:{fonte}">
<tr><td align="center">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid {linha}">
  <tr><td style="height:6px;background:{azul};background-image:linear-gradient(90deg,#00baff,#006aff);font-size:0;line-height:0">&nbsp;</td></tr>
  <tr><td style="padding:26px 32px 8px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="vertical-align:middle"><img src="{logo_src}" alt="Loggi" height="30" style="display:block;height:30px;border:0"></td>
      <td align="right" style="vertical-align:middle;font-size:11px;font-weight:700;color:#8a96aa;letter-spacing:.08em;text-transform:uppercase">Portal Leves · Materiais</td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:18px 32px 4px">
    <span style="display:inline-block;background:#fff4d6;color:#9a6700;border-radius:999px;padding:5px 12px;font-size:11px;font-weight:800;letter-spacing:.06em;text-transform:uppercase">{_escape(selo)}</span>
    <div style="font-size:22px;font-weight:800;color:{texto};margin:14px 0 6px;letter-spacing:-.3px">Olá, {_escape(operacao)}</div>
    <div style="font-size:14px;line-height:1.65;color:{texto2}">Estamos acompanhando as devoluções de insumos das bases e {frase}</div>
  </td></tr>
  <tr><td style="padding:18px 32px 0">
    <div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em;margin-bottom:8px">Pendentes de devolução{(" em " + _escape(competencia)) if competencia else " hoje"} · {_fmt(total)} itens{(" · prazo " + _escape(prazo)) if prazo else ""}</div>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid {linha};border-radius:12px;border-collapse:separate"><tr>{blocos}</tr></table>
    {(f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fff5f4;border-radius:12px;margin-top:12px"><tr>'
      f'<td style="padding:12px 18px;font-size:13px;color:#7a271a">Valor dos insumos pendentes</td>'
      f'<td align="right" style="padding:12px 18px;font-size:18px;font-weight:800;color:#b42318">{_brl(valor)}</td></tr></table>') if valor else ""}
  </td></tr>
  <tr><td style="padding:20px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#eaf3ff;border-radius:12px"><tr>
      <td style="padding:16px 18px;font-size:14px;line-height:1.6;color:{texto}"><b>Está com alguma dificuldade para devolver?</b><br>
      <span style="color:{texto2}">Pode ser coleta, transporte, quantidade divergente ou dúvida no portal. Responda este e-mail contando o que está acontecendo que a gente ajuda a resolver.</span></td>
    </tr></table>
  </td></tr>
  {AVISO_FOTO_HTML}
  <tr><td align="center" style="padding:24px 32px 6px">
    <a href="https://levesloggiapp-1.streamlit.app/" style="display:inline-block;background:{azul};color:#ffffff;text-decoration:none;font-weight:700;font-size:14px;padding:13px 26px;border-radius:10px">Registrar devolução no portal</a>
  </td></tr>
  <tr><td style="padding:22px 32px 26px">
    <div style="border-top:1px solid {linha};padding-top:14px;font-size:11px;color:#97a2b4;line-height:1.6">
      Portal Leves · Loggi · base {_escape(sigla)}
    </div>
  </td></tr>
</table>
</td></tr></table></body></html>"""


def enviar_alerta_devolucao(destinatario: str, operacao: str, sigla: str, n_devolucoes: int,
                            dias: int | None, ultima: str, pendentes: dict,
                            destinatarios_adicionais: list[str] | None = None,
                            competencia: str = "", prazo: str = "", valor: float | None = None) -> tuple[bool, str]:
    logo = _logo_loggi()
    corpo = corpo_alerta_devolucao(operacao, sigla, n_devolucoes, dias, ultima, pendentes,
                                   logo_src="cid:logo_loggi" if logo else LOGO_URL,
                                   competencia=competencia, prazo=prazo, valor=valor)
    situacao = "nenhuma devolução registrada" if n_devolucoes == 0 else f"{dias} dias sem devolução"
    texto = "\n".join([
        f"Olá, {operacao}.", "",
        f"Estamos acompanhando as devoluções de insumos: {situacao}.",
        f"Pendentes{(' em ' + competencia) if competencia else ' hoje'}: " + ", ".join(f"{int(pendentes.get(t, 0))} {n}" for t, n in
                                       (("SACA", "sacas"), ("GAYLORD", "gaylords"), ("PALLET", "pallets"))) + ".",
        "", AVISO_FOTO_TXT, "Está com alguma dificuldade para devolver? Responda este e-mail que a gente ajuda.",
        "Registrar devolução: https://levesloggiapp-1.streamlit.app/", "Portal Leves · Loggi"])
    return enviar_email(destinatario, f"Devolução de insumos · {sigla} · {situacao} | Portal Leves", corpo,
                        destinatarios_adicionais=destinatarios_adicionais, corpo_texto=texto,
                        imagens_inline=[("logo_loggi", logo, "image/png")] if logo else None)


def corpo_resumo_gdl(competencia: str, prazo: str, linhas: list[dict], logo_src: str = "cid:logo_loggi") -> str:
    """Resumo para os GDL: Leves sem devolver, com quantidade e valor pendente do mês."""
    azul, texto, texto2, linha = "#006aff", "#14213d", "#66728a", "#e3e9f2"
    fonte = "Montserrat,Segoe UI,Arial,Helvetica,sans-serif"
    th = (f"font-size:10.5px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.05em;"
          f"padding:9px 6px;border-bottom:1px solid {linha};text-align:center")
    td = f"padding:9px 6px;border-bottom:1px solid {linha};font-size:12.5px;color:{texto};text-align:center"
    corpo, tot = "", {"SACA": 0, "GAYLORD": 0, "PALLET": 0, "total": 0, "valor": 0.0}
    for r in linhas:
        for k in tot:
            tot[k] += r.get(k, 0) or 0
        cor = "#9a6700" if r.get("situacao") != "Nunca devolveu" else "#b42318"
        corpo += (f'<tr><td style="{td};text-align:left"><b style="color:{azul}">{_escape(r["sigla"])}</b>'
                  f'<div style="font-size:11px;color:{texto2}">{_escape(r.get("nome", ""))}</div></td>'
                  f'<td style="{td};color:{cor};font-weight:700">{_escape(r.get("sem_devolver", ""))}</td>'
                  f'<td style="{td}">{_fmt(r["SACA"])}</td><td style="{td}">{_fmt(r["GAYLORD"])}</td>'
                  f'<td style="{td}">{_fmt(r["PALLET"])}</td><td style="{td};font-weight:800;color:#b42318">{_fmt(r["total"])}</td>'
                  f'<td style="{td};font-weight:700">{_brl(r["valor"])}</td></tr>')
    corpo += (f'<tr><td style="{td};text-align:left;font-weight:800;border-bottom:0">Total · {len(linhas)} base(s)</td><td style="{td};border-bottom:0"></td>'
              f'<td style="{td};font-weight:800;border-bottom:0">{_fmt(tot["SACA"])}</td><td style="{td};font-weight:800;border-bottom:0">{_fmt(tot["GAYLORD"])}</td>'
              f'<td style="{td};font-weight:800;border-bottom:0">{_fmt(tot["PALLET"])}</td>'
              f'<td style="{td};font-weight:800;color:#b42318;border-bottom:0">{_fmt(tot["total"])}</td>'
              f'<td style="{td};font-weight:800;border-bottom:0">{_brl(tot["valor"])}</td></tr>')
    return f"""<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;padding:0;background:#f3f6fa">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6fa;padding:28px 12px;font-family:{fonte}">
<tr><td align="center">
<table role="presentation" width="720" cellpadding="0" cellspacing="0" style="max-width:720px;width:100%;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid {linha}">
  <tr><td style="height:6px;background:{azul};background-image:linear-gradient(90deg,#00baff,#006aff);font-size:0;line-height:0">&nbsp;</td></tr>
  <tr><td style="padding:26px 32px 8px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="vertical-align:middle"><img src="{logo_src}" alt="Loggi" height="30" style="display:block;height:30px;border:0"></td>
      <td align="right" style="vertical-align:middle;font-size:11px;font-weight:700;color:#8a96aa;letter-spacing:.08em;text-transform:uppercase">Portal Leves · Materiais</td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:18px 32px 4px">
    <span style="display:inline-block;background:#fdecec;color:#b42318;border-radius:999px;padding:5px 12px;font-size:11px;font-weight:800;letter-spacing:.06em;text-transform:uppercase">Leves sem devolução</span>
    {('<span style="display:inline-block;background:#fff4d6;color:#9a6700;border-radius:999px;padding:5px 12px;font-size:11px;font-weight:700;margin-left:6px">Prazo ' + _escape(prazo) + '</span>') if prazo else ''}
    <div style="font-size:22px;font-weight:800;color:{texto};margin:14px 0 6px;letter-spacing:-.3px">Resumo de {_escape(competencia)}</div>
    <div style="font-size:14px;line-height:1.65;color:{texto2}">Bases Leve que não registraram devolução (ou estão há mais de 15 dias sem devolver), com o saldo
      pendente de <b style="color:{texto}">{_escape(competencia)}</b> e o valor que representa.</div>
  </td></tr>
  <tr><td style="padding:16px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="background:#f7f9fc;border-radius:12px;padding:14px 16px" width="50%"><div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em">Bases</div>
        <div style="font-size:24px;font-weight:800;color:{texto}">{len(linhas)}</div></td>
      <td width="12"></td>
      <td style="background:#fff5f4;border-radius:12px;padding:14px 16px" width="50%"><div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em">Valor pendente · {_fmt(tot["total"])} itens</div>
        <div style="font-size:24px;font-weight:800;color:#b42318">{_brl(tot["valor"])}</div></td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:16px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid {linha};border-radius:12px;border-collapse:separate">
      <tr><th style="{th};text-align:left">Base</th><th style="{th}">Sem devolver</th><th style="{th}">Sacas</th><th style="{th}">Gaylords</th>
          <th style="{th}">Pallets</th><th style="{th}">Pendente</th><th style="{th}">Valor</th></tr>
      {corpo}
    </table>
  </td></tr>
  <tr><td style="padding:22px 32px 26px">
    <div style="border-top:1px solid {linha};padding-top:14px;font-size:11px;color:#97a2b4;line-height:1.6">
      Enviado pelo Portal Leves · Loggi. Os valores consideram só o mês vigente: meses anteriores já foram fechados.
    </div>
  </td></tr>
</table>
</td></tr></table></body></html>"""


def enviar_resumo_gdl(destinatarios: list[str], competencia: str, prazo: str, linhas: list[dict]) -> tuple[bool, str]:
    destinatarios = [d for d in dict.fromkeys(e.strip() for e in destinatarios) if d]
    if not destinatarios:
        return False, "Nenhum GDL com e-mail cadastrado."
    logo = _logo_loggi()
    corpo = corpo_resumo_gdl(competencia, prazo, linhas, logo_src="cid:logo_loggi" if logo else LOGO_URL)
    valor = sum(r.get("valor", 0) for r in linhas)
    texto = "\n".join([f"Leves sem devolução — {competencia}" + (f" (prazo {prazo})" if prazo else ""), ""]
                       + [f"- {r['sigla']} ({r.get('sem_devolver', '')}): {r['total']} itens, {_brl(r['valor'])}" for r in linhas]
                       + ["", f"Total: {len(linhas)} bases, {_brl(valor)}", "Portal Leves · Loggi"])
    return enviar_email(destinatarios[0],
                        f"Leves sem devolução · {competencia} · {len(linhas)} bases · {_brl(valor)} | Portal Leves",
                        corpo, destinatarios_adicionais=destinatarios[1:], corpo_texto=texto,
                        imagens_inline=[("logo_loggi", logo, "image/png")] if logo else None)


def corpo_resumo_pendencias_gdl(competencia: str, prazo: str, linhas: list[dict],
                                logo_src: str = "cid:logo_loggi") -> str:
    """Resumo para os GDL: TODAS as bases com saldo pendente no mês (mesmo visual do resumo sem devolução).

    `linhas`: sigla, nome, recebido, enviado, SACA, GAYLORD, PALLET, total, valor.
    Pendente = enviado − recebido no CD.
    """
    azul, texto, texto2, linha = "#006aff", "#14213d", "#66728a", "#e3e9f2"
    fonte = "Montserrat,Segoe UI,Arial,Helvetica,sans-serif"
    # Estilos da tabela definidos UMA vez (classes) em vez de repetidos em cada
    # célula: com ~150 bases o e-mail passava de 102 KB e o Gmail cortava o fim.
    estilo = (f"<style>table.lt td{{padding:8px 5px;border-bottom:1px solid {linha};font-size:12.5px;color:{texto};"
              f"text-align:center}}table.lt th{{font-size:10.5px;font-weight:700;color:#8a96aa;text-transform:uppercase;"
              f"letter-spacing:.05em;padding:9px 5px;border-bottom:1px solid {linha};text-align:center}}"
              f"table.lt .l{{text-align:left}}.sg{{color:{azul};font-weight:700}}.nm{{font-size:11px;color:{texto2}}}"
              f".pe{{font-weight:800;color:#b42318}}.vl{{font-weight:700}}.g{{color:#0f7b5f;font-weight:700}}"
              f".a{{color:#9a6700;font-weight:700}}.r{{color:#b42318;font-weight:700}}"
              f"table.lt tr.tt td{{font-weight:800;border-bottom:0}}</style>")
    tot = {"SACA": 0, "GAYLORD": 0, "PALLET": 0, "total": 0, "valor": 0.0, "enviado": 0, "recebido": 0}
    partes = []
    for r in linhas:
        for k in tot:
            tot[k] += r.get(k, 0) or 0
        pct = 100 * (r.get("recebido", 0) or 0) / r["enviado"] if r.get("enviado") else 0
        cls = "g" if pct >= 80 else ("a" if pct >= 40 else "r")
        partes.append(f'<tr><td class="l"><span class="sg">{_escape(r["sigla"])}</span>'
                      f'<div class="nm">{_escape(r.get("nome", ""))}</div></td>'
                      f'<td class="{cls}">{pct:.0f}%</td><td>{_fmt(r["SACA"])}</td><td>{_fmt(r["GAYLORD"])}</td>'
                      f'<td>{_fmt(r["PALLET"])}</td><td class="pe">{_fmt(r["total"])}</td>'
                      f'<td class="vl">{_brl(r["valor"])}</td></tr>')
    pct_tot = 100 * tot["recebido"] / tot["enviado"] if tot["enviado"] else 0
    partes.append(f'<tr class="tt"><td class="l">Total · {len(linhas)} base(s)</td><td>{pct_tot:.0f}%</td>'
                  f'<td>{_fmt(tot["SACA"])}</td><td>{_fmt(tot["GAYLORD"])}</td><td>{_fmt(tot["PALLET"])}</td>'
                  f'<td class="pe">{_fmt(tot["total"])}</td><td>{_brl(tot["valor"])}</td></tr>')
    corpo = "".join(partes)
    return f"""<!doctype html><html><head><meta charset="utf-8">{estilo}</head><body style="margin:0;padding:0;background:#f3f6fa">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6fa;padding:28px 12px;font-family:{fonte}">
<tr><td align="center">
<table role="presentation" width="760" cellpadding="0" cellspacing="0" style="max-width:760px;width:100%;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid {linha}">
  <tr><td style="height:6px;background:{azul};background-image:linear-gradient(90deg,#00baff,#006aff);font-size:0;line-height:0">&nbsp;</td></tr>
  <tr><td style="padding:26px 32px 8px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="vertical-align:middle"><img src="{logo_src}" alt="Loggi" height="30" style="display:block;height:30px;border:0"></td>
      <td align="right" style="vertical-align:middle;font-size:11px;font-weight:700;color:#8a96aa;letter-spacing:.08em;text-transform:uppercase">Portal Leves · Materiais</td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:18px 32px 4px">
    <span style="display:inline-block;background:#fff4d6;color:#9a6700;border-radius:999px;padding:5px 12px;font-size:11px;font-weight:800;letter-spacing:.06em;text-transform:uppercase">Leves com saldo pendente</span>
    {('<span style="display:inline-block;background:#eaf3ff;color:#0050c8;border-radius:999px;padding:5px 12px;font-size:11px;font-weight:700;margin-left:6px">Prazo ' + _escape(prazo) + '</span>') if prazo else ''}
    <div style="font-size:22px;font-weight:800;color:{texto};margin:14px 0 6px;letter-spacing:-.3px">Resumo de pendências · {_escape(competencia)}</div>
    <div style="font-size:14px;line-height:1.65;color:{texto2}">Todas as bases Leve com insumos de <b style="color:{texto}">{_escape(competencia)}</b>
      ainda não recebidos no CD, com a quantidade por insumo e o valor que representam.</div>
  </td></tr>
  <tr><td style="padding:16px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="background:#f7f9fc;border-radius:12px;padding:14px 16px" width="50%"><div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em">Bases com pendência</div>
        <div style="font-size:24px;font-weight:800;color:{texto}">{len(linhas)}</div></td>
      <td width="12"></td>
      <td style="background:#fff5f4;border-radius:12px;padding:14px 16px" width="50%"><div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em">Valor pendente · {_fmt(tot["total"])} itens</div>
        <div style="font-size:24px;font-weight:800;color:#b42318">{_brl(tot["valor"])}</div></td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:16px 32px 0">
    <table class="lt" role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid {linha};border-radius:12px;border-collapse:separate">
      <tr><th class="l">Base</th><th>% devolvido</th><th>Sacas</th><th>Gaylords</th><th>Pallets</th><th>Pendente</th><th>Valor</th></tr>
      {corpo}
    </table>
  </td></tr>
  <tr><td style="padding:22px 32px 26px">
    <div style="border-top:1px solid {linha};padding-top:14px;font-size:11px;color:#97a2b4;line-height:1.6">
      Enviado pelo Portal Leves · Loggi. Pendente = enviado no mês − recebido no CD. Ordenado pelo valor pendente.
    </div>
  </td></tr>
</table>
</td></tr></table></body></html>"""


def enviar_resumo_pendencias_gdl(destinatarios: list[str], competencia: str, prazo: str,
                                 linhas: list[dict]) -> tuple[bool, str]:
    destinatarios = [d for d in dict.fromkeys(e.strip() for e in destinatarios) if d]
    if not destinatarios:
        return False, "Nenhum GDL com e-mail cadastrado."
    logo = _logo_loggi()
    corpo = corpo_resumo_pendencias_gdl(competencia, prazo, linhas,
                                        logo_src="cid:logo_loggi" if logo else LOGO_URL)
    valor = sum(r.get("valor", 0) for r in linhas)
    texto = "\n".join([f"Leves com saldo pendente — {competencia}" + (f" (prazo {prazo})" if prazo else ""), ""]
                      + [f"- {r['sigla']}: {r['total']} itens pendentes, {_brl(r['valor'])}"
                         for r in linhas]
                      + ["", f"Total: {len(linhas)} bases, {_brl(valor)}", "Portal Leves · Loggi"])
    return enviar_email(destinatarios[0],
                        f"Leves com saldo pendente · {competencia} · {len(linhas)} bases · {_brl(valor)} | Portal Leves",
                        corpo, destinatarios_adicionais=destinatarios[1:], corpo_texto=texto,
                        imagens_inline=[("logo_loggi", logo, "image/png")] if logo else None)


def corpo_fechamento_gdl(competencia: str, prazo: str, contestar_ate: str, linhas: list[dict],
                         logo_src: str = "cid:logo_loggi", nome_planilha: str = "") -> str:
    """Fechamento da competência para os GDL: bases com insumos não recebidos no CD,
    que serão cobrados, e o prazo para contestar antes do chamado ao time contábil.

    `linhas`: sigla, nome, SACA, GAYLORD, PALLET, total, valor (ordenadas pelo valor).
    """
    azul, texto, texto2, linha = "#006aff", "#14213d", "#66728a", "#e3e9f2"
    fonte = "Montserrat,Segoe UI,Arial,Helvetica,sans-serif"
    # Estilos por classe (definidos uma vez): com muitas bases o Gmail corta e-mails acima de ~102 KB.
    estilo = (f"<style>table.lt td{{padding:8px 5px;border-bottom:1px solid {linha};font-size:12.5px;color:{texto};"
              f"text-align:center}}table.lt th{{font-size:10.5px;font-weight:700;color:#8a96aa;text-transform:uppercase;"
              f"letter-spacing:.05em;padding:9px 5px;border-bottom:1px solid {linha};text-align:center}}"
              f"table.lt .l{{text-align:left}}.sg{{color:{azul};font-weight:700}}.nm{{font-size:11px;color:{texto2}}}"
              f".pe{{font-weight:800;color:#b42318}}.vl{{font-weight:700}}"
              f"table.lt tr.tt td{{font-weight:800;border-bottom:0}}</style>")
    tot = {"SACA": 0, "GAYLORD": 0, "PALLET": 0, "total": 0, "valor": 0.0}
    partes = []
    for r in linhas:
        for k in tot:
            tot[k] += r.get(k, 0) or 0
        partes.append(f'<tr><td class="l"><span class="sg">{_escape(r["sigla"])}</span>'
                      f'<div class="nm">{_escape(r.get("nome", ""))}</div></td>'
                      f'<td>{_fmt(r.get("SACA", 0))}</td><td>{_fmt(r.get("GAYLORD", 0))}</td>'
                      f'<td>{_fmt(r.get("PALLET", 0))}</td><td class="pe">{_fmt(r["total"])}</td>'
                      f'<td class="vl">{_brl(r["valor"])}</td></tr>')
    partes.append(f'<tr class="tt"><td class="l">Total · {len(linhas)} base(s)</td>'
                  f'<td>{_fmt(tot["SACA"])}</td><td>{_fmt(tot["GAYLORD"])}</td><td>{_fmt(tot["PALLET"])}</td>'
                  f'<td class="pe">{_fmt(tot["total"])}</td><td>{_brl(tot["valor"])}</td></tr>')
    anexo_txt = (f'A planilha <b>{_escape(nome_planilha)}</b>, anexada, traz o detalhe por base e insumo.'
                 if nome_planilha else "A planilha anexada traz o detalhe por base e insumo.")
    return f"""<!doctype html><html><head><meta charset="utf-8">{estilo}</head><body style="margin:0;padding:0;background:#f3f6fa">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6fa;padding:28px 12px;font-family:{fonte}">
<tr><td align="center">
<table role="presentation" width="720" cellpadding="0" cellspacing="0" style="max-width:720px;width:100%;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid {linha}">
  <tr><td style="height:6px;background:{azul};background-image:linear-gradient(90deg,#00baff,#006aff);font-size:0;line-height:0">&nbsp;</td></tr>
  <tr><td style="padding:26px 32px 8px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="vertical-align:middle"><img src="{logo_src}" alt="Loggi" height="30" style="display:block;height:30px;border:0"></td>
      <td align="right" style="vertical-align:middle;font-size:11px;font-weight:700;color:#8a96aa;letter-spacing:.08em;text-transform:uppercase">Portal Leves · Materiais</td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:18px 32px 4px">
    <span style="display:inline-block;background:#fdecec;color:#b42318;border-radius:999px;padding:5px 12px;font-size:11px;font-weight:800;letter-spacing:.06em;text-transform:uppercase">Fechamento · {_escape(competencia)}</span>
    <span style="display:inline-block;background:#fff4d6;color:#9a6700;border-radius:999px;padding:5px 12px;font-size:11px;font-weight:700;margin-left:6px">Contestação até {_escape(contestar_ate)}</span>
    <div style="font-size:22px;font-weight:800;color:{texto};margin:14px 0 6px;letter-spacing:-.3px">Fechamento de {_escape(competencia)}</div>
    <div style="font-size:14px;line-height:1.65;color:{texto2}">O prazo de devolução de <b style="color:{texto}">{_escape(competencia)}</b>
      terminou em {_escape(prazo)}. As bases abaixo têm insumos que <b style="color:{texto}">não foram recebidos no CD</b> e serão cobrados.</div>
  </td></tr>
  <tr><td style="padding:16px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#fff4d6;border:1px solid #f5d28a;border-radius:12px"><tr>
      <td style="padding:14px 18px;font-size:14px;line-height:1.6;color:#7a4f00">
        <b>Prazo para contestar: até {_escape(contestar_ate)} (3 dias úteis).</b><br>
        Se algum valor não confere, responda este e-mail até essa data informando a base e o motivo.
        Depois disso, seguimos com a abertura do chamado para o time contábil.</td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:16px 32px 0">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="background:#f7f9fc;border-radius:12px;padding:14px 16px" width="50%"><div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em">Bases a cobrar</div>
        <div style="font-size:24px;font-weight:800;color:{texto}">{len(linhas)}</div></td>
      <td width="12"></td>
      <td style="background:#fff5f4;border-radius:12px;padding:14px 16px" width="50%"><div style="font-size:11px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.06em">Valor a cobrar · {_fmt(tot["total"])} itens</div>
        <div style="font-size:24px;font-weight:800;color:#b42318">{_brl(tot["valor"])}</div></td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:16px 32px 0">
    <table class="lt" role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid {linha};border-radius:12px;border-collapse:separate">
      <tr><th class="l">Base</th><th>Sacas</th><th>Gaylords</th><th>Pallets</th><th>Itens</th><th>Valor</th></tr>
      {"".join(partes)}
    </table>
  </td></tr>
  <tr><td style="padding:22px 32px 26px">
    <div style="border-top:1px solid {linha};padding-top:14px;font-size:11px;color:#97a2b4;line-height:1.6">
      {anexo_txt} Valores = insumos enviados no mês − recebidos no CD, pelo preço unitário de cada insumo.
      Enviado pelo Portal Leves · Loggi.
    </div>
  </td></tr>
</table>
</td></tr></table></body></html>"""


def enviar_fechamento_gdl(destinatarios: list[str], competencia: str, prazo: str, contestar_ate: str,
                          linhas: list[dict], planilha: bytes, nome_planilha: str) -> tuple[bool, str]:
    """E-mail de fechamento da competência, com a planilha das pendências anexada.

    Vai para a lista fixa DESTINOS_FECHAMENTO (+ materiais@loggi.com em cópia), todos
    visíveis no e-mail. `destinatarios` (GDL do cadastro) só entra se a lista fixa estiver vazia.
    """
    destinatarios = [d for d in dict.fromkeys(e.strip() for e in (DESTINOS_FECHAMENTO or destinatarios)) if d]
    if not destinatarios:
        return False, "Nenhum destinatário para o fechamento."
    logo = _logo_loggi()
    corpo = corpo_fechamento_gdl(competencia, prazo, contestar_ate, linhas,
                                 logo_src="cid:logo_loggi" if logo else LOGO_URL, nome_planilha=nome_planilha)
    valor = sum(r.get("valor", 0) for r in linhas)
    texto = "\n".join(
        [f"Fechamento de {competencia} — prazo de devolução encerrado em {prazo}.", "",
         "Bases com insumos não recebidos no CD, que serão cobrados:"]
        + [f"- {r['sigla']}: {r['total']} itens, {_brl(r['valor'])}" for r in linhas]
        + ["", f"Total: {len(linhas)} bases, {_brl(valor)}.", "",
           f"Prazo para contestar: até {contestar_ate} (3 dias úteis). Responda este e-mail com a base e o motivo.",
           "Depois disso, seguimos com a abertura do chamado para o time contábil.",
           f"Planilha com o detalhe em anexo: {nome_planilha}", "Portal Leves · Loggi"])
    return enviar_email(
        destinatarios[0],
        f"Fechamento · {competencia} · {len(linhas)} bases · {_brl(valor)} · contestação até {contestar_ate} | Portal Leves",
        corpo, copias=destinatarios[1:], corpo_texto=texto,
        anexos=[(nome_planilha, planilha,
                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")],
        imagens_inline=[("logo_loggi", logo, "image/png")] if logo else None)


def enviar_fotos_devolucao(dev: dict, itens: list[dict], anexos: list[tuple[str, bytes, str]],
                           competencia_label: str, reply_to: str | None = None) -> tuple[bool, str]:
    """Fotos anexadas pelo Leve ao registrar a devolução → e-mail para o time de Materiais.

    Assunto com o número da devolução para achar fácil no Gmail ("[Fotos de devolução] DEV-…").
    """
    azul, texto, texto2, linha = "#006aff", "#14213d", "#66728a", "#e3e9f2"
    fonte = "Montserrat,Segoe UI,Arial,Helvetica,sans-serif"
    sigla = _escape(dev.get("destino", ""))
    logo = _logo_loggi()
    logo_src = "cid:logo_loggi" if logo else LOGO_URL
    # Data e hora em que o Leve registrou a devolução no portal (horário de Brasília).
    quando = ""
    try:
        from datetime import datetime as _dt
        _d = _dt.strptime(str(dev.get("data_criacao", "")).strip()[:19], "%Y-%m-%d %H:%M:%S")
        quando = f"{_d:%d/%m/%Y} às {_d:%H:%M}"
    except ValueError:
        quando = str(dev.get("data_criacao", "") or "").strip()
    quando_html = (f' em <b style="color:{texto}">{_escape(quando)}</b>') if quando else ""
    linhas = "".join(
        f'<tr><td style="padding:10px 12px;border-bottom:{"1px solid " + linha if n < len(itens) - 1 else "0"};font-size:13px;color:{texto}">'
        f'<span style="background:#eaf3ff;color:{azul};border-radius:999px;padding:4px 10px;font-size:12px;font-weight:700">'
        f'{_escape(str(i["tipo"]).upper())}</span></td>'
        f'<td style="padding:10px 12px;border-bottom:{"1px solid " + linha if n < len(itens) - 1 else "0"};font-size:14px;text-align:center;font-weight:800;color:{texto}">'
        f'{_fmt(i["qtd_declarada"])}</td></tr>' for n, i in enumerate(itens))
    corpo = f"""<!doctype html><html><head><meta charset="utf-8"></head><body style="margin:0;padding:0;background:#f3f6fa">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f3f6fa;padding:24px 12px;font-family:{fonte}">
<tr><td align="center">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="max-width:600px;width:100%;background:#ffffff;border-radius:16px;overflow:hidden;border:1px solid {linha}">
  <tr><td style="height:6px;background:{azul};background-image:linear-gradient(90deg,#00baff,#006aff);font-size:0;line-height:0">&nbsp;</td></tr>
  <tr><td style="padding:26px 32px 8px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
      <td style="vertical-align:middle"><img src="{logo_src}" alt="Loggi" height="30" style="display:block;height:30px;border:0"></td>
      <td align="right" style="vertical-align:middle;font-size:11px;font-weight:700;color:#8a96aa;letter-spacing:.08em;text-transform:uppercase">Portal Leves · Materiais</td>
    </tr></table>
  </td></tr>
  <tr><td style="padding:18px 32px 4px">
    <span style="display:inline-block;background:#eaf3ff;color:#0050c8;border-radius:999px;padding:5px 12px;font-size:11px;font-weight:800;letter-spacing:.06em;text-transform:uppercase">&#128247; Fotos de devolução</span>
    <div style="font-size:22px;font-weight:800;color:{texto};margin:14px 0 6px;letter-spacing:-.3px">{_escape(dev.get("id", ""))} · {sigla}</div>
    <div style="font-size:14px;line-height:1.65;color:{texto2}">{_escape(dev.get("usuario", ""))} registrou{quando_html} uma devolução de
      <b style="color:{texto}">{_escape(competencia_label)}</b> com {len(anexos)} foto(s) anexada(s).
      Placa <b style="color:{texto}">{_escape(dev.get("placa", "") or "—")}</b>.</div>
  </td></tr>
  <tr><td style="padding:16px 32px 4px">
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="border:1px solid {linha};border-radius:12px;border-collapse:separate">
      <tr><th style="padding:9px 12px;font-size:10.5px;font-weight:700;color:#8a96aa;text-align:left;text-transform:uppercase;letter-spacing:.05em;border-bottom:1px solid {linha}">Insumo</th>
          <th style="padding:9px 12px;font-size:10.5px;font-weight:700;color:#8a96aa;text-transform:uppercase;letter-spacing:.05em;border-bottom:1px solid {linha}">Quantidade declarada</th></tr>
      {linhas}
    </table>
  </td></tr>
  {('<tr><td style="padding:10px 32px 0;font-size:13px;color:' + texto2 + '">Observação: ' + _escape(dev.get("obs", "")) + '</td></tr>') if dev.get("obs") else ''}
  <tr><td style="padding:22px 32px 26px">
    <div style="border-top:1px solid {linha};padding-top:14px;font-size:11px;color:#97a2b4;line-height:1.6">
      As fotos estão anexadas a este e-mail. Comunicado automático do Portal Leves · Loggi.</div>
  </td></tr>
</table>
</td></tr></table></body></html>"""
    texto_puro = "\n".join([f"Fotos de devolução {dev.get('id', '')} · {dev.get('destino', '')} · {competencia_label}",
                            f"{dev.get('usuario', '')} · placa {dev.get('placa', '') or '—'}"
                            + (f" · registrada em {quando}" if quando else ""), ""]
                           + [f"- {str(i['tipo']).title()}: {i['qtd_declarada']}" for i in itens]
                           + ["", f"{len(anexos)} foto(s) anexada(s).", "Portal Leves · Loggi"])
    assunto = f"[Fotos de devolução] {dev.get('id', '')} · {dev.get('destino', '')} · {competencia_label} | Portal Leves"
    return enviar_email(EMAIL_COPIA_FIXA, assunto, corpo, reply_to=reply_to, anexos=anexos,
                        corpo_texto=texto_puro, copia_fixa=False,
                        imagens_inline=[("logo_loggi", logo, "image/png")] if logo else None)


def corpo_cobranca(operacao: str, competencia_label: str, prazo: str, itens: list[dict], total: int, precos: dict | None = None) -> str:
    tabela, _ = _tabela_itens(itens, "qtd", "Quantidade", precos)
    return f"""
    <div style="font-family:Arial,Helvetica,sans-serif;color:#1a1a1a;max-width:770px;margin:0 auto">
      <div style="text-align:center;margin-bottom:8px">
        <img src="{LOGO_URL}" alt="Loggi" width="110" style="display:block;margin:0 auto;height:auto">
      </div>
      <div style="color:#6e6e6e;letter-spacing:2px;text-transform:uppercase;font-size:11px;margin-bottom:16px;text-align:center">Portal LEVES</div>
      <p>Olá, <b>{operacao}</b>.</p>
      <p>Referente à competência <b>{competencia_label}</b>, identificamos insumos enviados que <b>não foram devolvidos até o prazo</b> ({prazo}). Segue o detalhamento para acerto:</p>
      {tabela}
      <p style="color:#6e6e6e;font-size:13px">Este é um aviso automático do Portal LEVES. Em caso de dúvida, responda a este e-mail.</p>
    </div>
    """
