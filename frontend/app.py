from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

app = FastAPI(
    title="Risk Engine Frontend",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

templates = Jinja2Templates(directory="/app/templates")


@app.get("/health")
async def health():
    return {"status": "ok", "service": "risk-engine-frontend"}


@app.get("/ui-preview", response_class=HTMLResponse)
async def preview(request: Request):
    return templates.TemplateResponse(
        request, "preview.html", {}
    )


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    """Render login form using the backend-owned CSRF session."""
    import httpx

    headers = {}

    if request.headers.get("cookie"):
        headers["cookie"] = request.headers["cookie"]

    try:
        async with httpx.AsyncClient(
            timeout=5.0,
            trust_env=False,
        ) as client:
            backend = await client.get(
                "http://risk-engine-api-haproxy:18080/_internal/ui/bootstrap",
                headers=headers,
            )
    except httpx.RequestError:
        return HTMLResponse(
            "Backend temporarily unavailable",
            status_code=503,
        )

    if backend.status_code != 200:
        return HTMLResponse(
            "Session initialization failed",
            status_code=502,
        )

    csrf = backend.json().get("csrf")

    if not isinstance(csrf, str) or not csrf:
        return HTMLResponse(
            "Invalid session initialization",
            status_code=502,
        )

    response = templates.TemplateResponse(
        request,
        "login.html",
        {"csrf": csrf, "error": None},
    )

    response.headers["Cache-Control"] = "no-store"

    for cookie in backend.headers.get_list("set-cookie"):
        response.headers.append("set-cookie", cookie)

    return response


@app.get("/user", response_class=HTMLResponse)
async def operator_page(request: Request):
    """Render operator dashboard using backend-authorized data."""
    import httpx
    from fastapi.responses import RedirectResponse

    headers = {}

    if request.headers.get("cookie"):
        headers["cookie"] = request.headers["cookie"]

    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            backend = await client.get(
                "http://risk-engine-api-haproxy:18080/_internal/ui/operator",
                headers=headers,
            )
    except httpx.RequestError:
        return HTMLResponse(
            "Backend temporarily unavailable",
            status_code=503,
        )

    if backend.status_code in (301, 302, 303, 307, 308, 401):
        return RedirectResponse("/login", status_code=303)

    if backend.status_code == 403:
        return HTMLResponse("Доступ запрещён", status_code=403)

    if backend.status_code != 200:
        return HTMLResponse(
            "Unable to load operator data",
            status_code=502,
        )

    try:
        data = backend.json()
        user = data["user"]
        rows = data["rows"]
        csrf = data["csrf"]

        if user["role"] != "user" or not isinstance(csrf, str):
            raise ValueError("Invalid operator response")
    except (ValueError, KeyError, TypeError):
        return HTMLResponse(
            "Invalid backend response",
            status_code=502,
        )

    result = request.query_params.get("result")

    if result not in ("created", "invalid"):
        result = None

    response = templates.TemplateResponse(
        request,
        "user.html",
        {
            "user": user,
            "rows": rows,
            "csrf": csrf,
            "result": result,
        },
    )

    response.headers["Cache-Control"] = "no-store"

    for cookie in backend.headers.get_list("set-cookie"):
        response.headers.append("set-cookie", cookie)

    return response


@app.get("/admin", response_class=HTMLResponse)
async def administrator_page(request: Request):
    """Render administrator UI from backend-authorized data."""
    import httpx
    from fastapi.responses import RedirectResponse

    headers = {}

    if request.headers.get("cookie"):
        headers["cookie"] = request.headers["cookie"]

    try:
        async with httpx.AsyncClient(
            timeout=10.0,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            backend = await client.get(
                "http://risk-engine-api-haproxy:18080/_internal/ui/admin",
                headers=headers,
            )
    except httpx.RequestError:
        return HTMLResponse(
            "Backend temporarily unavailable",
            status_code=503,
        )

    if backend.status_code in (301, 302, 303, 307, 308, 401):
        return RedirectResponse("/login", status_code=303)

    if backend.status_code == 403:
        return HTMLResponse(
            "Доступ запрещён",
            status_code=403,
        )

    if backend.status_code != 200:
        return HTMLResponse(
            "Administrator data unavailable",
            status_code=502,
        )

    try:
        data = backend.json()

        admin = data["admin"]
        stats = data["stats"]
        users = data["users"]
        alerts = data["alerts"]
        csrf = data["csrf"]

        if (
            admin["role"] != "admin"
            or not isinstance(csrf, str)
            or not csrf
            or not isinstance(users, list)
            or not isinstance(alerts, list)
            or not isinstance(stats, dict)
        ):
            raise ValueError("Invalid administrator response")

    except (ValueError, KeyError, TypeError):
        return HTMLResponse(
            "Invalid backend response",
            status_code=502,
        )

    response = templates.TemplateResponse(
        request,
        "admin.html",
        {
            "admin": admin,
            "stats": stats,
            "users": users,
            "alerts": alerts,
            "csrf": csrf,
        },
    )

    response.headers["Cache-Control"] = "no-store"

    for cookie in backend.headers.get_list("set-cookie"):
        response.headers.append("set-cookie", cookie)

    return response


async def _render_case_page(request: Request, api_path: str, template: str):
    """Render a case page using an authorized backend JSON response."""
    import httpx
    from fastapi.responses import RedirectResponse

    headers = {}

    if request.headers.get("cookie"):
        headers["cookie"] = request.headers["cookie"]

    try:
        async with httpx.AsyncClient(
            timeout=15.0,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            backend = await client.get(
                "http://risk-engine-api-haproxy:18080" + api_path,
                headers=headers,
                params=list(request.query_params.multi_items()),
            )
    except httpx.RequestError:
        return HTMLResponse(
            "Backend temporarily unavailable",
            status_code=503,
        )

    if backend.status_code in (301, 302, 303, 307, 308, 401):
        return RedirectResponse("/login", status_code=303)

    if backend.status_code == 403:
        return HTMLResponse("Доступ запрещён", status_code=403)

    if backend.status_code in (404, 422):
        return HTMLResponse(
            "Расследование не найдено или параметры некорректны",
            status_code=backend.status_code,
        )

    if backend.status_code != 200:
        return HTMLResponse(
            "Case Management temporarily unavailable",
            status_code=502,
        )

    try:
        data = backend.json()
        if not isinstance(data, dict) or "admin" not in data:
            raise ValueError("Invalid response")
    except (ValueError, TypeError):
        return HTMLResponse(
            "Invalid Case Management response",
            status_code=502,
        )

    response = templates.TemplateResponse(
        request,
        template,
        data,
    )

    response.headers["Cache-Control"] = "no-store"

    for cookie in backend.headers.get_list("set-cookie"):
        response.headers.append("set-cookie", cookie)

    return response


@app.get("/admin/cases", response_class=HTMLResponse)
async def case_queue_page(request: Request):
    return await _render_case_page(
        request,
        "/_internal/ui/cases",
        "cases.html",
    )


@app.get("/admin/cases/{alert_id}", response_class=HTMLResponse)
async def case_detail_page(alert_id: str, request: Request):
    from urllib.parse import quote

    return await _render_case_page(
        request,
        "/_internal/ui/cases/" + quote(alert_id, safe=""),
        "case_detail.html",
    )
