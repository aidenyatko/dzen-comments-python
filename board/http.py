import json
import time
import uuid
from django.http import JsonResponse

class RequestPolicy:
    messages = {400:"Invalid request", 401:"Authentication required", 403:"Request denied",
                404:"Not found", 405:"Method not allowed", 409:"Account unavailable",
                413:"File too large", 429:"Try again shortly", 503:"Service unavailable"}
    codes = {400:"invalid", 401:"unauthorized", 403:"forbidden", 404:"not_found",
             405:"method", 409:"conflict", 413:"too_large", 429:"rate_limited"}

    def __init__(self, get_response):
        self.get_response = get_response

    def dispatch(self, request, route):
        if request.method == "POST" and (request.content_type != "application/json"
            or request.headers.get("Sec-Fetch-Site") == "cross-site"):
            return JsonResponse({}, status=403)
        return self.get_response(request)

    def __call__(self, request):
        start = time.monotonic()
        rid = uuid.uuid4().hex
        route = request.path if request.path in ("/captcha","/graphql","/health","/comments","/preview","/search") else (
            "/auth" if request.path.startswith("/auth/") else "/other")
        try:
            response = self.dispatch(request, route)
        except Exception:
            response = JsonResponse({}, status=503)
        status = response.status_code
        if status >= 400:
            try:
                info = json.loads(response.content)
            except (ValueError, AttributeError):
                info = {}
            message = self.messages[503] if status >= 500 else info.get("error", self.messages.get(status, "Invalid request"))
            code = "unavailable" if status >= 500 else info.get("code", self.codes.get(status, "invalid"))
            body = {"error":message,"code":code,"requestId":rid}
            if route == "/graphql":
                body["errors"] = [{"message":message}]
            response = JsonResponse(body, status=status)
            if status == 429:
                response["Retry-After"] = "60"
        response["Cache-Control"] = "no-store"
        response["X-Request-ID"] = rid
        response["X-Frame-Options"] = "DENY"
        response["Referrer-Policy"] = "no-referrer"
        print(json.dumps({"requestId":rid, "route":route, "method":request.method, "status":status,
                          "ms":round((time.monotonic()-start)*1000, 1)}), flush=True)
        return response
