async def _ids(client) -> set[int]:
    r = await client.get("/api/matters")
    assert r.status_code == 200, r.text
    return {m["id"] for m in r.json()}


async def test_partner_creates_matter_and_leads_it(firm):
    m = firm["matter"]
    assert m["lead_partner_id"] == firm["paula_user"]["id"]

    members = (await firm["paula"].get(f"/api/matters/{m['id']}/members")).json()
    lead = [x for x in members if x["is_lead"]]
    assert len(lead) == 1 and lead[0]["user_id"] == firm["paula_user"]["id"]


async def test_associates_and_paralegals_cannot_open_matters(firm):
    for who in ("alex", "pam"):
        r = await firm[who].post("/api/matters", json={
            "matter_number": "X-1", "name": "Nope", "client_name": "Nobody",
        })
        assert r.status_code == 403


async def test_admin_must_name_a_partner_as_lead(firm):
    admin = firm["admin"]
    no_lead = await admin.post("/api/matters", json={"matter_number": "A-1", "name": "N", "client_name": "C"})
    assert no_lead.status_code == 400

    associate_lead = await admin.post("/api/matters", json={
        "matter_number": "A-1", "name": "N", "client_name": "C", "lead_partner_id": firm["alex_user"]["id"],
    })
    assert associate_lead.status_code == 400

    ok = await admin.post("/api/matters", json={
        "matter_number": "A-1", "name": "N", "client_name": "C", "lead_partner_id": firm["peter_user"]["id"],
    })
    assert ok.status_code == 201


async def test_duplicate_matter_number_rejected(firm):
    r = await firm["paula"].post("/api/matters", json={
        "matter_number": "2026-001", "name": "Dup", "client_name": "C",
    })
    assert r.status_code == 409


async def test_team_sees_matter_outsiders_do_not(firm):
    mid = firm["matter"]["id"]
    assert mid in await _ids(firm["paula"])   # lead
    assert mid in await _ids(firm["alex"])    # team member
    assert mid not in await _ids(firm["pam"])     # same firm, not on team
    assert mid not in await _ids(firm["peter"])   # even a partner, if not on team

    # Direct access is 404 (not 403) so outsiders can't tell the matter exists.
    assert (await firm["pam"].get(f"/api/matters/{mid}")).status_code == 404
    assert (await firm["peter"].get(f"/api/matters/{mid}")).status_code == 404


async def test_other_firm_can_never_see_matter(firm):
    mid = firm["matter"]["id"]
    rival = firm["rival_admin"]
    assert mid not in await _ids(rival)
    assert (await rival.get(f"/api/matters/{mid}")).status_code == 404
    assert (await rival.get(f"/api/matters/{mid}/members")).status_code == 404


async def test_admin_sees_all_firm_matters(firm):
    assert firm["matter"]["id"] in await _ids(firm["admin"])


async def test_only_lead_or_admin_manage_team(firm):
    mid = firm["matter"]["id"]
    pam_id = firm["pam_user"]["id"]

    # Alex is on the team but isn't the lead.
    r = await firm["alex"].post(f"/api/matters/{mid}/members", json={"user_id": pam_id})
    assert r.status_code == 403

    r = await firm["paula"].post(f"/api/matters/{mid}/members", json={"user_id": pam_id})
    assert r.status_code == 201
    assert mid in await _ids(firm["pam"])

    r = await firm["admin"].delete(f"/api/matters/{mid}/members/{pam_id}")
    assert r.status_code == 204
    assert mid not in await _ids(firm["pam"])


async def test_cannot_add_people_from_another_firm(firm):
    mid = firm["matter"]["id"]
    rival_admin_id = (await firm["rival_admin"].get("/api/auth/me")).json()["user"]["id"]
    r = await firm["paula"].post(f"/api/matters/{mid}/members", json={"user_id": rival_admin_id})
    assert r.status_code == 404


async def test_cannot_remove_lead_partner(firm):
    mid = firm["matter"]["id"]
    r = await firm["admin"].delete(f"/api/matters/{mid}/members/{firm['paula_user']['id']}")
    assert r.status_code == 400


async def test_changing_lead_adds_new_lead_to_team(firm):
    mid = firm["matter"]["id"]
    peter_id = firm["peter_user"]["id"]
    r = await firm["paula"].patch(f"/api/matters/{mid}", json={"lead_partner_id": peter_id})
    assert r.status_code == 200
    assert r.json()["lead_partner_id"] == peter_id
    assert mid in await _ids(firm["peter"])


async def test_partner_who_leads_matters_cannot_be_demoted(firm):
    r = await firm["admin"].patch(f"/api/users/{firm['paula_user']['id']}", json={"role": "associate"})
    assert r.status_code == 409


async def test_role_change_applies_without_relogin(firm):
    # Pam is promoted to partner; her existing session can open matters right away.
    r = await firm["admin"].patch(f"/api/users/{firm['pam_user']['id']}", json={"role": "partner"})
    assert r.status_code == 200
    r = await firm["pam"].post("/api/matters", json={"matter_number": "P-1", "name": "N", "client_name": "C"})
    assert r.status_code == 201
