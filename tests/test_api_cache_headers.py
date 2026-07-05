from fastapi import Response
from fastapi.testclient import TestClient

from app.main import app, set_api_cache_headers


def test_set_api_cache_headers_marks_dynamic_api_no_store():
    response = Response()

    set_api_cache_headers(response)

    assert response.headers["Cache-Control"] == "no-store, no-cache, must-revalidate, max-age=0"
    assert response.headers["Pragma"] == "no-cache"
    assert response.headers["Expires"] == "0"


def test_api_http_responses_are_no_store():
    response = TestClient(app).get("/api/health")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store, no-cache, must-revalidate, max-age=0"
    assert response.headers["Pragma"] == "no-cache"
    assert response.headers["Expires"] == "0"
