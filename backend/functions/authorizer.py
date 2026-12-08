"""API Gateway Lambda TOKEN authorizer (design 7.2, 7.3; Req 1.2, 1.4, 3.5).

``user_handler`` validates user access JWTs (aud ``kbdc-api``, typ ``access``).
The seeker authorizer was removed by Change 001 (search is public).

It checks signature, ``alg``, ``kid``, issuer ``kbdc-<env>``, audience,
token type, ``exp`` / ``nbf`` / ``iat`` (30 s skew) and ``jti`` via
``utils.jwt.decode``.

On success it returns an IAM policy allowing only the called method, with a
context the backend handlers read (never values from the request):
``user_id``, ``role``, ``tv`` (token version).

This layer checks the token only. Account status, token version and the
stored role are re-checked in the backend (``utils.rbac``, task 4.2).

Any invalid token raises ``Exception("Unauthorized")``, which API Gateway
turns into 401 with the standard error body (gateway response, task 1.6).
Result caching is disabled (TTL 0) in the template.
"""

from __future__ import annotations

from typing import Any, Mapping

from utils import config, jwt
from utils.logging import get_logger

_log = get_logger("authorizer")

JWT_KEYS_ENV = "SECRET_JWT_KEYS"
USER_AUDIENCE = "kbdc-api"
USER_ROLES = ("donor", "admin", "super_admin")


def issuer() -> str:
    return f"kbdc-{config.env_name()}"


def _keys() -> jwt.SigningKeys:
    return jwt.SigningKeys.from_secret(config.get_secret_json(JWT_KEYS_ENV))


def _policy(principal: str, method_arn: str, context: Mapping[str, Any]) -> dict:
    return {
        "principalId": principal,
        "policyDocument": {
            "Version": "2012-10-17",
            "Statement": [{"Action": "execute-api:Invoke", "Effect": "Allow", "Resource": method_arn}],
        },
        "context": dict(context),
    }


def _unauthorized(kind: str, reason: str) -> Exception:
    # Reason codes only (no token, no claims) go to the log.
    _log.info("authorizer_denied", extra={"authorizer": kind, "reason": reason})
    return Exception("Unauthorized")


def _decode(event: Mapping[str, Any], *, audience: str, token_type: str, kind: str) -> dict:
    method_arn = event.get("methodArn")
    if not isinstance(method_arn, str) or not method_arn.startswith("arn:"):
        raise _unauthorized(kind, "bad_method_arn")
    try:
        token = jwt.bearer_token(event.get("authorizationToken"))
        return jwt.decode(token, _keys(), issuer=issuer(), audience=audience, token_type=token_type)
    except jwt.TokenError as exc:
        raise _unauthorized(kind, exc.reason) from None


def user_handler(event: Mapping[str, Any], context: Any) -> dict:
    claims = _decode(event, audience=USER_AUDIENCE, token_type="access", kind="user")
    sub, role, tv = claims.get("sub"), claims.get("role"), claims.get("tv")
    if not isinstance(sub, str) or not sub or role not in USER_ROLES or isinstance(tv, bool) or not isinstance(tv, int):
        raise _unauthorized("user", "bad_claims")
    return _policy(sub, event["methodArn"], {"user_id": sub, "role": role, "tv": tv})

