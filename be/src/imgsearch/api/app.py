"""HTTP API and web pages, behind a login (imgsearch.auth).

  public        GET /healthz, GET /login, /static/* (css, js, fonts; no data), POST /api/login, POST /api/register (open sign-up, normal users only),
                POST /api/login/supabase (instead of /api/login when IMGSEARCH_SUPABASE_URL is set;
                /api/register then makes the account at Supabase)
  user, admin   GET / (search page), /search, /search/image, /search/similar, /images/<id>.jpg,
                GET /api/me, POST /api/me/password, POST /api/logout
  admin         GET /admin (review + accounts page), /api/admin/*, POST /admin/reload,
                POST / DELETE /api/admin/images/<id>/hide (take an image down / restore it)
  service       X-Imgsearch-Token header (project tools): everything a user or admin can do

Every response carries a strict Content-Security-Policy and no-referrer. A state-changing request
made with a session must send X-CSRF-Token and come from this origin.

Run:  PYTHONPATH=be/src be/.venv/bin/uvicorn imgsearch.api.app:app --host 127.0.0.1 --port 8100
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi import Path as Path_
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .. import auth, config, db, review, takedown
from ..search.service import SearchService
from .app_p1 import COOKIE_SECURE, CSP, Credentials, LOGIN_MAX_PER_IP, LOGIN_WINDOW_S, SAFE_METHODS, SIGNUP_MAX_PER_IP, SIGNUP_WINDOW_S, Signup, SupabaseToken, WEB_DIR, _check_origin, _image_card, _image_urls, _ip, _login_attempts, _page, _signup_attempts, admin_page, api_login, api_login_supabase, app, home, lifespan, login_page, old_ui, principal, require_admin, require_user, security_headers, state  # noqa: F401
from .app_p2 import HistoryDelete, PasswordChange, SavedImage, _remember, api_logout, api_me, api_password, api_register, api_suggest, healthz, image, my_history, my_history_delete, my_saved, my_saved_add, search, search_agent, search_image, search_similar  # noqa: F401
from .app_p3 import Answer, ImageDecision, IncomingBatch, MAX_CSV_UPLOAD, _STATUS, _graph_session, _last_sync, _neo, _node_out, _read_upload, admin_images_decide, admin_images_entities, admin_images_entity, admin_images_export, admin_images_history, admin_images_import, admin_images_stats, admin_incoming_push, admin_incoming_scan, admin_incoming_upload, admin_review_answer, admin_review_export, admin_review_import, admin_review_items, admin_review_summary, my_saved_delete, reload_metadata  # noqa: F401
from .app_p4 import EdgeRef, NewUser, NodeEdit, NodeNew, Takedown, UserChange, admin_create_user, admin_delete_user, admin_graph_add_edge, admin_graph_create, admin_graph_delete, admin_graph_delete_edge, admin_graph_edit, admin_graph_neighborhood, admin_graph_node, admin_graph_search, admin_hidden, admin_hide_image, admin_unhide_image, admin_users  # noqa: F401
from .app_p5 import admin_audit, admin_update_user  # noqa: F401
