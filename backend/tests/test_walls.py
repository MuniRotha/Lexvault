"""
Ethical walls are the most important rule in the system, so they get the most tests.
"""
from app.db.models import User
from app.services.access import accessible_matter_ids


async def _wall(firm, user_key, reason="Previously advised the opposing party"):
    mid = firm["matter"]["id"]
    return await firm["admin"].post(f"/api/matters/{mid}/walls", json={
        "user_id": firm[f"{user_key}_user"]["id"], "reason": reason,
    })


async def test_wall_removes_member_and_hides_matter(firm):
    mid = firm["matter"]["id"]
    assert (await firm["alex"].get(f"/api/matters/{mid}")).status_code == 200

    r = await _wall(firm, "alex")
    assert r.status_code == 201

    ids = {m["id"] for m in (await firm["alex"].get("/api/matters")).json()}
    assert mid not in ids
    assert (await firm["alex"].get(f"/api/matters/{mid}")).status_code == 404
    assert (await firm["alex"].get(f"/api/matters/{mid}/members")).status_code == 404

    members = (await firm["paula"].get(f"/api/matters/{mid}/members")).json()
    assert firm["alex_user"]["id"] not in {m["user_id"] for m in members}


async def test_walled_person_cannot_be_added_back(firm):
    mid = firm["matter"]["id"]
    await _wall(firm, "pam")
    for manager in ("paula", "admin"):
        r = await firm[manager].post(f"/api/matters/{mid}/members", json={"user_id": firm["pam_user"]["id"]})
        assert r.status_code == 409


async def test_lead_partner_cannot_be_walled(firm):
    r = await _wall(firm, "paula")
    assert r.status_code == 409


async def test_walled_partner_cannot_become_lead(firm):
    mid = firm["matter"]["id"]
    await _wall(firm, "peter")
    r = await firm["paula"].patch(f"/api/matters/{mid}", json={"lead_partner_id": firm["peter_user"]["id"]})
    assert r.status_code == 409


async def test_only_admin_manages_walls(firm):
    mid = firm["matter"]["id"]
    r = await firm["paula"].post(f"/api/matters/{mid}/walls", json={
        "user_id": firm["pam_user"]["id"], "reason": "conflict",
    })
    assert r.status_code == 403
    assert (await firm["paula"].get(f"/api/matters/{mid}/walls")).status_code == 403


async def test_wall_list_shows_reason(firm):
    mid = firm["matter"]["id"]
    await _wall(firm, "pam", reason="Sister works at Globex")
    walls = (await firm["admin"].get(f"/api/matters/{mid}/walls")).json()
    assert len(walls) == 1
    assert walls[0]["user_name"] == "Pam Paralegal"
    assert walls[0]["reason"] == "Sister works at Globex"


async def test_double_wall_rejected(firm):
    assert (await _wall(firm, "pam")).status_code == 201
    assert (await _wall(firm, "pam")).status_code == 409


async def test_lifting_wall_does_not_restore_membership(firm):
    mid = firm["matter"]["id"]
    await _wall(firm, "alex")
    r = await firm["admin"].delete(f"/api/matters/{mid}/walls/{firm['alex_user']['id']}")
    assert r.status_code == 204

    # Still not on the team — someone has to add Alex back on purpose.
    assert (await firm["alex"].get(f"/api/matters/{mid}")).status_code == 404
    r = await firm["paula"].post(f"/api/matters/{mid}/members", json={"user_id": firm["alex_user"]["id"]})
    assert r.status_code == 201
    assert (await firm["alex"].get(f"/api/matters/{mid}")).status_code == 200


async def test_wall_beats_admin_role(new_client, firm):
    """Walls apply to everyone. A second admin walls the first; the first loses sight of the matter."""
    from tests.conftest import add_user, login

    mid = firm["matter"]["id"]
    admin2_user = await add_user(firm["admin"], "admin2@smithlee.com", "admin", "Second Admin")
    admin2 = await login(new_client, "admin2@smithlee.com")
    admin1_id = (await firm["admin"].get("/api/auth/me")).json()["user"]["id"]

    r = await admin2.post(f"/api/matters/{mid}/walls", json={"user_id": admin1_id, "reason": "Personal conflict"})
    assert r.status_code == 201
    assert (await firm["admin"].get(f"/api/matters/{mid}")).status_code == 404
    # ...and the walled admin can't lift their own wall, because they can't see the matter.
    assert (await firm["admin"].delete(f"/api/matters/{mid}/walls/{admin1_id}")).status_code == 404
    assert admin2_user["role"] == "admin"


async def test_rival_firm_admin_cannot_touch_walls(firm):
    mid = firm["matter"]["id"]
    r = await firm["rival_admin"].post(f"/api/matters/{mid}/walls", json={
        "user_id": firm["alex_user"]["id"], "reason": "sneaky",
    })
    assert r.status_code == 404


async def test_wall_is_audited(firm):
    await _wall(firm, "alex")
    log = (await firm["admin"].get("/api/audit", params={"action": "wall.created"})).json()
    assert len(log) == 1
    assert log[0]["detail"]["user_id"] == firm["alex_user"]["id"]
    assert log[0]["detail"]["removed_from_team"] is True


async def test_audit_log_is_firm_private_and_admin_only(firm):
    assert (await firm["paula"].get("/api/audit")).status_code == 403
    rival_log = (await firm["rival_admin"].get("/api/audit")).json()
    assert all(entry["action"] in {"firm.created"} for entry in rival_log)


async def test_accessible_matter_ids_respects_walls(firm, session_factory):
    """
    This is the function Phase 2 will feed into the document search filter.
    Test it directly: team member -> included; walled -> excluded; admin -> excluded.
    """
    mid = firm["matter"]["id"]
    async with session_factory() as db:
        alex = await db.get(User, firm["alex_user"]["id"])
        assert mid in await accessible_matter_ids(db, alex)

    await _wall(firm, "alex")

    async with session_factory() as db:
        alex = await db.get(User, firm["alex_user"]["id"])
        assert mid not in await accessible_matter_ids(db, alex)

        admin_id = (await firm["admin"].get("/api/auth/me")).json()["user"]["id"]
        admin = await db.get(User, admin_id)
        assert mid not in await accessible_matter_ids(db, admin)
