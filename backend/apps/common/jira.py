import os
import json
import base64
import urllib.request
import urllib.error
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from apps.common.permissions import IsTIOrAdminUserRole


def _resolve_jira_env_credentials(params=None):
    params = params or {}
    domain = (params.get('domain') or os.environ.get('JIRA_BASE_URL', '')).strip().rstrip('/')
    email = (params.get('email') or os.environ.get('JIRA_USER_EMAIL', '')).strip()
    api_token = (params.get('api_token') or os.environ.get('JIRA_API_TOKEN', '')).strip()
    project_key = (params.get('project_key') or os.environ.get('JIRA_PROJECT_KEY', '')).strip().upper()
    if domain and not domain.startswith('http://') and not domain.startswith('https://'):
        domain = f"https://{domain}"
    return domain, email, api_token, project_key


class JiraTestConnectionView(APIView):
    """
    Valida credenciales reales contra Jira Cloud API v3 (/rest/api/3/myself).
    No simula conexiones: si faltan variables de entorno o token, responde HTTP 400.
    """
    permission_classes = [IsTIOrAdminUserRole]

    def _execute(self, request):
        params = request.data if request.method == 'POST' else request.query_params
        domain, email, api_token, project_key = _resolve_jira_env_credentials(params)

        if not domain or not email or not api_token:
            return Response(
                {
                    "success": False,
                    "configured": False,
                    "message": "Credenciales de Jira Cloud no configuradas en el servidor (JIRA_BASE_URL, JIRA_USER_EMAIL, JIRA_API_TOKEN).",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        url = f"{domain}/rest/api/3/myself"
        auth_b64 = base64.b64encode(f"{email}:{api_token}".encode('utf-8')).decode('utf-8')
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Basic {auth_b64}", "Accept": "application/json"},
        )

        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode('utf-8'))
                    display_name = data.get('displayName', email)
                    return Response(
                        {
                            "success": True,
                            "configured": True,
                            "message": f"Conexión verificada con Jira Cloud como '{display_name}'.",
                            "user": display_name,
                            "email": data.get('emailAddress', email),
                            "project": project_key,
                        }
                    )
                return Response(
                    {"success": False, "message": f"Respuesta inesperada de Jira: HTTP {resp.status}"},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
        except urllib.error.HTTPError as e:
            err_msg = f"HTTP {e.code}: {e.reason}"
            if e.code == 401:
                err_msg = "Error 401: Credenciales inválidas en Atlassian Jira Cloud."
            elif e.code == 404:
                err_msg = f"Error 404: Dominio de Jira no encontrado ({domain})."
            return Response({"success": False, "message": err_msg}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"success": False, "message": f"Error de conexión con Jira Cloud: {str(e)}"},
                status=status.HTTP_502_BAD_GATEWAY,
            )

    def post(self, request):
        return self._execute(request)

    def get(self, request):
        return self._execute(request)


class JiraCreateIssueView(APIView):
    """
    Crea un issue real en Jira Cloud API v3. Sin simulaciones si falta token.
    """
    permission_classes = [IsTIOrAdminUserRole]

    def post(self, request):
        domain, email, api_token, project_key = _resolve_jira_env_credentials(request.data)
        summary = str(request.data.get('summary', '')).strip()
        description = str(request.data.get('description', '')).strip()
        issue_type = str(request.data.get('issue_type', 'Task')).strip() or 'Task'

        if not domain or not email or not api_token or not project_key:
            return Response(
                {"success": False, "message": "Jira Cloud no está configurado en el servidor."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not summary:
            return Response(
                {"success": False, "message": "El campo 'summary' es obligatorio."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        url = f"{domain}/rest/api/3/issue"
        auth_b64 = base64.b64encode(f"{email}:{api_token}".encode('utf-8')).decode('utf-8')
        body = {
            "fields": {
                "project": {"key": project_key},
                "summary": summary,
                "description": {
                    "type": "doc",
                    "version": 1,
                    "content": [
                        {
                            "type": "paragraph",
                            "content": [{"type": "text", "text": description or summary}],
                        }
                    ],
                },
                "issuetype": {"name": issue_type},
            }
        }

        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode('utf-8'),
            headers={
                "Authorization": f"Basic {auth_b64}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method='POST',
        )

        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                if resp.status in (200, 201):
                    data = json.loads(resp.read().decode('utf-8'))
                    key = data.get('key', '')
                    return Response(
                        {
                            "success": True,
                            "key": key,
                            "url": f"{domain}/browse/{key}",
                            "message": f"Issue {key} creado en Jira Cloud.",
                        },
                        status=status.HTTP_201_CREATED,
                    )
                return Response(
                    {"success": False, "message": f"Respuesta inesperada de Jira: HTTP {resp.status}"},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
        except urllib.error.HTTPError as e:
            raw_err = e.read().decode('utf-8', errors='ignore')
            return Response(
                {"success": False, "message": f"Error Jira HTTP {e.code}: {raw_err}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            return Response(
                {"success": False, "message": f"Error creando issue en Jira: {str(e)}"},
                status=status.HTTP_502_BAD_GATEWAY,
            )
