"""
Tests for the /galeria router (admin upload + caption + publish + delete).
Cloudinary and social-publish calls are mocked.
"""
from unittest.mock import patch

import pytest

from models import GaleriaPost


@pytest.fixture()
def post(db):
    p = GaleriaPost(
        titulo="Atención podológica",
        descripcion="Cuidado de tus pies",
        media_url="https://cdn/podologa/galeria/abc.jpg",
        media_type="image",
        published=False,
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


# ── Auth ───────────────────────────────────────────────────────────────────────

def test_admin_actions_require_auth(client):
    assert client.post("/galeria/1/publicar").status_code == 401
    assert client.delete("/galeria/1").status_code == 401
    assert client.patch("/galeria/1", data={"titulo": "Hola"}).status_code == 401


# ── List ───────────────────────────────────────────────────────────────────────

def test_listar_posts(client, post):
    resp = client.get("/galeria")
    assert resp.status_code == 200
    assert len(resp.json()) == 1
    assert resp.json()[0]["titulo"] == "Atención podológica"


# ── Create ─────────────────────────────────────────────────────────────────────

def test_crear_post_rejects_bad_type(client, auth_headers):
    resp = client.post(
        "/galeria",
        data={"titulo": "Nota"},
        files={"file": ("a.txt", b"hello", "text/plain")},
        headers=auth_headers,
    )
    assert resp.status_code == 415


def test_crear_post_ok(client, auth_headers, db):
    with patch("routers.galeria._upload_to_cloudinary", return_value=("https://cdn/x.jpg", "image")):
        resp = client.post(
            "/galeria",
            data={"titulo": "Nuevo post", "descripcion": "desc"},
            files={"file": ("x.jpg", b"\xff\xd8\xff", "image/jpeg")},
            headers=auth_headers,
        )
    assert resp.status_code == 201
    body = resp.json()
    assert body["titulo"] == "Nuevo post"
    assert body["published"] is False
    assert db.query(GaleriaPost).count() == 1


def test_crear_post_with_publicar_runs_social(client, auth_headers, db):
    with patch("routers.galeria._upload_to_cloudinary", return_value=("https://cdn/x.jpg", "image")), \
         patch("routers.galeria.publish_to_all_accounts", return_value=[
             {"platform": "facebook", "id": "fb1"},
             {"platform": "instagram", "id": "ig1"},
         ]) as pub:
        resp = client.post(
            "/galeria",
            data={"titulo": "Promo", "publicar": "true"},
            files={"file": ("x.jpg", b"\xff\xd8\xff", "image/jpeg")},
            headers=auth_headers,
        )
    assert resp.status_code == 201
    pub.assert_called_once()
    # background task marks it published with the returned IDs
    post = db.query(GaleriaPost).filter(GaleriaPost.titulo == "Promo").first()
    db.refresh(post)
    assert post.published is True
    assert post.fb_post_id == "fb1"
    assert post.ig_post_id == "ig1"


# ── Edit ───────────────────────────────────────────────────────────────────────

NUEVA_FOTO = {"file": ("n.jpg", b"\xff\xd8\xff", "image/jpeg")}


def test_editar_textos_keeps_file_and_social_state(client, auth_headers, db, post):
    post.published, post.fb_post_id = True, "fb1"
    db.commit()
    with patch("routers.galeria._upload_to_cloudinary") as up, \
         patch("routers.galeria._delete_from_cloudinary") as rm, \
         patch("routers.galeria.publish_to_all_accounts") as pub:
        resp = client.patch(
            f"/galeria/{post.id}", data={"titulo": "Título nuevo", "descripcion": ""}, headers=auth_headers,
        )
    assert resp.status_code == 200
    body = resp.json()
    assert (body["titulo"], body["descripcion"]) == ("Título nuevo", None)
    assert body["media_url"] == "https://cdn/podologa/galeria/abc.jpg"
    assert (body["published"], body["fb_post_id"]) == (True, "fb1")
    for fn in (up, rm, pub):
        fn.assert_not_called()


def test_editar_replaces_file_and_deletes_the_old_one(client, auth_headers, post):
    with patch("routers.galeria._upload_to_cloudinary", return_value=("https://cdn/n.mp4", "video")), \
         patch("routers.galeria._delete_from_cloudinary") as rm:
        resp = client.patch(
            f"/galeria/{post.id}", data={"titulo": "Con video"}, files=NUEVA_FOTO, headers=auth_headers,
        )
    assert (resp.json()["media_url"], resp.json()["media_type"]) == ("https://cdn/n.mp4", "video")
    rm.assert_called_once_with("https://cdn/podologa/galeria/abc.jpg", "image")


def test_editar_failed_upload_keeps_everything(client, auth_headers, db, post):
    with patch("routers.galeria.cloudinary.uploader.upload", side_effect=OSError("sin red")), \
         patch("routers.galeria._delete_from_cloudinary") as rm:
        resp = client.patch(
            f"/galeria/{post.id}", data={"titulo": "Otro"}, files=NUEVA_FOTO, headers=auth_headers,
        )
    assert resp.status_code == 500
    rm.assert_not_called()
    db.refresh(post)
    assert (post.titulo, post.media_url) == ("Atención podológica", "https://cdn/podologa/galeria/abc.jpg")


def test_editar_succeeds_even_if_old_file_cannot_be_deleted(client, auth_headers, post):
    with patch("routers.galeria._upload_to_cloudinary", return_value=("https://cdn/n.jpg", "image")), \
         patch("routers.galeria._delete_from_cloudinary", side_effect=OSError("sin red")):
        resp = client.patch(
            f"/galeria/{post.id}", data={"titulo": "Otro"}, files=NUEVA_FOTO, headers=auth_headers,
        )
    assert resp.status_code == 200


@pytest.mark.parametrize("data,files,code", [
    ({"titulo": "x"}, None, 422),
    ({"titulo": "Nota"}, {"file": ("a.txt", b"hola", "text/plain")}, 415),
])
def test_editar_rejects_bad_input(client, auth_headers, post, data, files, code):
    resp = client.patch(f"/galeria/{post.id}", data=data, files=files, headers=auth_headers)
    assert resp.status_code == code


def test_editar_404(client, auth_headers):
    assert client.patch("/galeria/9999", data={"titulo": "Hola"}, headers=auth_headers).status_code == 404


# ── Caption ────────────────────────────────────────────────────────────────────

def test_generar_caption(client, auth_headers, post):
    with patch("routers.galeria.generate_caption", return_value="Caption generada ✨"):
        resp = client.post(
            f"/galeria/{post.id}/generar-caption",
            json={"tono": "cálido"},
            headers=auth_headers,
        )
    assert resp.status_code == 200
    assert resp.json()["caption"] == "Caption generada ✨"


def test_generar_caption_404(client, auth_headers):
    resp = client.post("/galeria/9999/generar-caption", json={}, headers=auth_headers)
    assert resp.status_code == 404


# ── Publish ────────────────────────────────────────────────────────────────────

def test_publicar_post(client, auth_headers, post):
    with patch("routers.galeria.publish_to_all_accounts", return_value=[]) as pub:
        resp = client.post(f"/galeria/{post.id}/publicar", json={"caption": "Hola"}, headers=auth_headers)
    assert resp.status_code == 200
    pub.assert_called_once()


def test_publicar_all_fail_keeps_unpublished(client, auth_headers, db, post, caplog):
    with patch("routers.galeria.publish_to_all_accounts", return_value=[
        {"platform": "facebook", "error": "x"}, {"platform": "instagram", "error": "x"},
    ]):
        client.post(f"/galeria/{post.id}/publicar", json={}, headers=auth_headers)
    db.refresh(post)
    assert post.published is False
    assert "on facebook: x" in caplog.text
    assert "on instagram: x" in caplog.text
    assert {r.levelname for r in caplog.records if "Social publish" in r.message} == {"ERROR"}  # emailed


def test_meta_resolves_page_id_placeholders(monkeypatch):
    from social import meta
    monkeypatch.setenv("FB_PAGE_ID", "111")
    monkeypatch.setenv("FB_PAGE_ACCESS_TOKEN", "t")
    monkeypatch.setenv("IG_BUSINESS_ACCOUNT_ID", "222")
    monkeypatch.setenv("IG_ACCESS_TOKEN", "t")
    with patch.object(meta, "_post_to_facebook", return_value={"platform": "facebook", "id": "f"}) as fb, \
         patch.object(meta, "_post_to_instagram", return_value={"platform": "instagram", "id": "i"}) as ig:
        results = meta.publish_to_all_accounts("https://x/y.jpg", "hola")
    assert fb.call_args.args[0] == "111"
    assert ig.call_args.args[0] == "222"
    assert all("error" not in r for r in results)


def test_publicar_post_404(client, auth_headers):
    resp = client.post("/galeria/9999/publicar", json={}, headers=auth_headers)
    assert resp.status_code == 404


# ── Delete ─────────────────────────────────────────────────────────────────────

def test_eliminar_post(client, auth_headers, db, post):
    with patch("routers.galeria._delete_from_cloudinary"):
        resp = client.delete(f"/galeria/{post.id}", headers=auth_headers)
    assert resp.status_code == 204
    assert db.query(GaleriaPost).count() == 0


def test_eliminar_post_404(client, auth_headers):
    assert client.delete("/galeria/9999", headers=auth_headers).status_code == 404
