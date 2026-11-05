from tests.conftest import PASSWORD, add_user, login, register_firm


async def test_register_firm_makes_first_user_admin(new_client):
    client, body = await register_firm(new_client)
    assert body["user"]["role"] == "admin"
    assert body["firm"]["slug"] == "smith-lee-llp"

    me = await client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "admin@smithlee.com"


async def test_auth_cookies_are_httponly(new_client):
    client = await new_client()
    r = await client.post("/api/auth/register-firm", json={
        "firm_name": "Cookie Firm", "full_name": "A", "email": "a@cookie.com", "password": PASSWORD,
    })
    set_cookies = r.headers.get_list("set-cookie")
    assert any("access_token=" in c and "HttpOnly" in c for c in set_cookies)
    assert any("refresh_token=" in c and "HttpOnly" in c for c in set_cookies)


async def test_duplicate_email_rejected(new_client):
    await register_firm(new_client)
    client = await new_client()
    r = await client.post("/api/auth/register-firm", json={
        "firm_name": "Other", "full_name": "B", "email": "ADMIN@smithlee.com", "password": PASSWORD,
    })
    assert r.status_code == 409


async def test_wrong_password_and_unknown_email_look_the_same(new_client):
    await register_firm(new_client)
    client = await new_client()
    wrong_pw = await client.post("/api/auth/login", json={"email": "admin@smithlee.com", "password": "nope-nope-nope"})
    no_user = await client.post("/api/auth/login", json={"email": "ghost@smithlee.com", "password": "nope-nope-nope"})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json() == no_user.json()


async def test_requests_without_login_are_rejected(new_client):
    client = await new_client()
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await client.get("/api/matters")).status_code == 401


async def test_logout_clears_session(new_client):
    client, _ = await register_firm(new_client)
    assert (await client.post("/api/auth/logout")).status_code == 204
    assert (await client.get("/api/auth/me")).status_code == 401


async def test_refresh_issues_new_session(new_client):
    client, _ = await register_firm(new_client)
    client.cookies.delete("access_token")  # simulate the 15-minute access token expiring
    assert (await client.get("/api/auth/me")).status_code == 401
    assert (await client.post("/api/auth/refresh")).status_code == 200
    assert (await client.get("/api/auth/me")).status_code == 200


async def test_change_password_logs_out_other_devices(new_client):
    laptop, _ = await register_firm(new_client)
    phone = await login(new_client, "admin@smithlee.com")

    r = await laptop.post("/api/auth/change-password", json={
        "current_password": PASSWORD, "new_password": "a-brand-new-password",
    })
    assert r.status_code == 200
    assert (await laptop.get("/api/auth/me")).status_code == 200  # this device stays in
    assert (await phone.get("/api/auth/me")).status_code == 401   # the other one is out


async def test_deactivated_user_is_locked_out_immediately(new_client):
    admin, _ = await register_firm(new_client)
    alex = await add_user(admin, "alex@smithlee.com", "associate")
    alex_client = await login(new_client, "alex@smithlee.com")

    r = await admin.patch(f"/api/users/{alex['id']}", json={"is_active": False})
    assert r.status_code == 200
    assert (await alex_client.get("/api/auth/me")).status_code == 401

    again = await new_client()
    r = await again.post("/api/auth/login", json={"email": "alex@smithlee.com", "password": PASSWORD})
    assert r.status_code == 403


async def test_only_admin_can_add_users(new_client):
    admin, _ = await register_firm(new_client)
    await add_user(admin, "alex@smithlee.com", "associate")
    alex = await login(new_client, "alex@smithlee.com")
    r = await alex.post("/api/users", json={
        "email": "x@smithlee.com", "full_name": "X", "role": "partner", "temporary_password": PASSWORD,
    })
    assert r.status_code == 403


async def test_admin_cannot_demote_or_deactivate_self(new_client):
    admin, body = await register_firm(new_client)
    me_id = body["user"]["id"]
    assert (await admin.patch(f"/api/users/{me_id}", json={"role": "associate"})).status_code == 400
    assert (await admin.patch(f"/api/users/{me_id}", json={"is_active": False})).status_code == 400


async def test_weak_password_rejected(new_client):
    client = await new_client()
    r = await client.post("/api/auth/register-firm", json={
        "firm_name": "Weak", "full_name": "W", "email": "w@weak.com", "password": "short",
    })
    assert r.status_code == 422
