"""Accounts, passwords and sessions (PostgreSQL tables users, sessions, audit_log).

Roles: "user" searches; "admin" also answers the review inbox and manages accounts. Project tools
(pipeline, MCP server, benchmarks) send X-Imgsearch-Token (.env IMGSEARCH_SERVICE_TOKEN)
and act as the built-in "service" account, with admin rights.

Security choices:
  passwords   scrypt (n=2^15, r=8, p=1, 16-byte salt), at least 10 characters
  sessions    random 32-byte token in an HttpOnly, SameSite=Strict cookie; only its SHA-256 is
              stored; 7 days, ended by logout, by a password change and by disabling the account
  CSRF        every state-changing request with a session carries the session's CSRF token
              (X-CSRF-Token); the API also refuses a foreign Origin
  brute force 5 wrong passwords lock the account for 15 minutes; unknown names cost the same time
  audit       logins (good and bad), logouts, account changes and review answers -> audit_log

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.auth create-user <name> --role admin
      ... auth passwd <name>        ... auth list
(the password is asked on the terminal, never passed as an argument or printed)
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import re
import secrets
import sys
import time
import urllib.error
import urllib.request

from . import config, db
from .auth_p1 import COOKIE, LOCK_MINUTES, MAX_FAILED, MIN_PASSWORD, PLACEHOLDER_DOMAIN, SESSION_CACHE_S, SESSION_DAYS, _DUMMY, _N, _P, _R, _new_session, _session_cache, _supabase, _token_hash, check_password_policy, create_user, delete_user, hash_password, list_users, login, supabase_login, supabase_signup, supabase_username, update_user, verify_password  # noqa: F401
from .auth_p2 import logout, main, service_token_ok, session_user  # noqa: F401


if __name__ == "__main__":
    sys.exit(main())
