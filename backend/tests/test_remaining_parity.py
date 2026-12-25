from fastapi.testclient import TestClient

from app.models import AnprEvent, utcnow
from app.qr import encode_matrix, qr_svg
from tests.test_auth_and_ops import login

ECC_M_PER_BLOCK = [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26]
ECC_M_BLOCKS = [0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5]


def _format_mask(modules: list[list[bool]]) -> int:
    bits = 0
    positions = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    for index, (row, col) in enumerate(positions):
        if modules[row][col]:
            bits |= 1 << index
    bits ^= 0b101010000010010
    data = bits >> 10
    return data & 0b111


def _mask_bit(mask: int, row: int, col: int) -> bool:
    if mask == 0:
        return (row + col) % 2 == 0
    if mask == 1:
        return row % 2 == 0
    if mask == 2:
        return col % 3 == 0
    if mask == 3:
        return (row + col) % 3 == 0
    if mask == 4:
        return (row // 2 + col // 3) % 2 == 0
    if mask == 5:
        return (row * col) % 2 + (row * col) % 3 == 0
    if mask == 6:
        return ((row * col) % 2 + (row * col) % 3) % 2 == 0
    return ((row + col) % 2 + (row * col) % 3) % 2 == 0


def _reserved(version: int) -> list[list[bool]]:
    size = version * 4 + 17
    reserved = [[False] * size for _ in range(size)]
    for row, col in ((0, 0), (0, size - 7), (size - 7, 0)):
        for dy in range(-1, 8):
            for dx in range(-1, 8):
                rr, cc = row + dy, col + dx
                if 0 <= rr < size and 0 <= cc < size:
                    reserved[rr][cc] = True
    for index in range(size):
        reserved[6][index] = True
        reserved[index][6] = True
    if version >= 2:
        count = version // 7 + 2
        step = 26 if version == 32 else ((version * 4 + count * 2 + 1) // (count * 2 - 2)) * 2
        positions = [6]
        cursor = size - 7
        for _ in range(count - 1):
            positions.insert(1, cursor)
            cursor -= step
        last = len(positions) - 1
        for i, row in enumerate(positions):
            for j, col in enumerate(positions):
                if (i == 0 and j == 0) or (i == 0 and j == last) or (i == last and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        reserved[row + dy][col + dx] = True
    for index in range(9):
        reserved[8][index] = True
        reserved[index][8] = True
    for index in range(8):
        reserved[8][size - 1 - index] = True
        reserved[size - 1 - index][8] = True
    reserved[size - 8][8] = True
    if version >= 7:
        for index in range(6):
            for offset in range(3):
                reserved[index][size - 11 + offset] = True
                reserved[size - 11 + offset][index] = True
    return reserved


def decode_qr(modules: list[list[bool]]) -> str:
    size = len(modules)
    version = (size - 17) // 4
    mask = _format_mask(modules)
    reserved = _reserved(version)
    bits: list[int] = []
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for row in rows:
            for delta in (0, 1):
                cc = col - delta
                if reserved[row][cc]:
                    continue
                dark = modules[row][cc]
                if _mask_bit(mask, row, cc):
                    dark = not dark
                bits.append(1 if dark else 0)
        upward = not upward
        col -= 2
    raw_bits = bits[: (len(bits) // 8) * 8]
    codewords = [int("".join(str(bit) for bit in raw_bits[index:index + 8]), 2) for index in range(0, len(raw_bits), 8)]
    block_count = ECC_M_BLOCKS[version]
    ecc_len = ECC_M_PER_BLOCK[version]
    raw = len(codewords)
    short_blocks = block_count - raw % block_count
    short_len = raw // block_count - ecc_len
    blocks = [[] for _ in range(block_count)]
    offset = 0
    max_len = short_len + 1
    for index in range(max_len):
        for block_index in range(block_count):
            length = short_len + (0 if block_index < short_blocks else 1)
            if index < length:
                blocks[block_index].append(codewords[offset])
                offset += 1
    data = [byte for block in blocks for byte in block]
    mode = data[0] >> 4
    assert mode == 0b0100
    if version < 10:
        length = ((data[0] & 0x0F) << 4) | (data[1] >> 4)
        payload = bytes(((data[index] & 0x0F) << 4) | (data[index + 1] >> 4) for index in range(1, 1 + length))
    else:
        length = ((data[0] & 0x0F) << 12) | (data[1] << 4) | (data[2] >> 4)
        payload = bytes(((data[index] & 0x0F) << 4) | (data[index + 1] >> 4) for index in range(2, 2 + length))
    return payload.decode("utf-8")


def test_local_qr_round_trip() -> None:
    samples = [
        "HELLO",
        "http://localhost:5173/pay/abc123",
        "https://superapp.ethiomobilemoney.et:38443/customer/downloadPage/en.html?businessType=h5Pay&tradeType=PayByQrCode&appId=demo&merchCode=123&prepayId=PREPAY&payToken=token&language=en_US",
    ]
    for sample in samples:
        matrix = encode_matrix(sample)
        assert matrix[0][:7] == [True] * 7
        assert decode_qr(matrix) == sample
        svg = qr_svg(sample)
        assert svg.startswith("<svg")
        assert "qrserver" not in svg


def test_qr_endpoint_returns_svg(client: TestClient) -> None:
    response = client.get("/api/qr.svg", params={"data": "http://localhost:5173/pay/demo"})
    assert response.status_code == 200
    assert "image/svg+xml" in response.headers["content-type"]
    assert response.text.startswith("<svg")


def test_kiosk_shows_unmatched_exit_plate(client: TestClient, db) -> None:
    login(client)
    db.add(AnprEvent(plate_number="ZZUNMATCH", lane="23", direction="exit", captured_at=utcnow()))
    db.commit()
    response = client.get("/api/kiosk?gate=23")
    assert response.status_code == 200, response.text
    current = response.json()["current"]
    assert current["plate_number"] == "ZZUNMATCH"
    assert current["status"] == "unmatched"
    assert current["match_status"] == "unmatched"


def test_dashboard_includes_exit_queue_and_split_revenue(client: TestClient) -> None:
    login(client)
    dashboard = client.get("/api/admin/dashboard")
    assert dashboard.status_code == 200
    payload = dashboard.json()
    assert "exitQueue" in payload
    assert "today" in payload["greeting"]
    assert "cash_today_cents" in payload["stats"]
    assert "telebirr_today_cents" in payload["stats"]


def test_reports_include_method_and_subscription_totals(client: TestClient) -> None:
    login(client)
    reports = client.get("/api/admin/reports")
    assert reports.status_code == 200, reports.text
    payload = reports.json()
    assert "by_method" in payload
    assert "subscription_revenue_cents" in payload
    assert payload["by_method"]


def test_sessions_search_and_inside_tab(client: TestClient) -> None:
    login(client)
    entry = client.post("/api/admin/entry", json={"plate_number": "AA555001", "passage_id": "21"})
    assert entry.status_code == 200, entry.text
    listed = client.get("/api/admin/parking-sessions?tab=inside&search=AA555001")
    assert listed.status_code == 200
    plates = [item["plate_number"] for item in listed.json()["items"]]
    assert "AA555001" in plates
    assert listed.json()["items"][0]["duration_label"]


def test_remember_login_sets_longer_cookie(client: TestClient) -> None:
    response = client.post("/api/auth/login", json={"email": "admin@parking.com", "password": "password", "remember": True})
    assert response.status_code == 200
    cookie = response.headers.get("set-cookie", "")
    assert "parking_session" in cookie


def _park_and_exit(client: TestClient, plate: str, passage_id: str) -> int:
    entry = client.post("/api/admin/entry", json={"plate_number": plate, "passage_id": "21"})
    assert entry.status_code == 200, entry.text
    session_id = entry.json()["session"]["id"]
    started = client.post(f"/api/admin/parking-sessions/{session_id}/start-exit", json={"passage_id": passage_id})
    assert started.status_code == 200, started.text
    return session_id


def test_kiosk_defaults_to_latest_exit_payment_gate(client: TestClient) -> None:
    login(client)
    _park_and_exit(client, "AA223232", "23")
    _park_and_exit(client, "AA731313", "731")
    response = client.get("/api/kiosk")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["selectedGateName"] == "West Exit 1"
    assert payload["current"]["plate_number"] == "AA731313"
    east = client.get("/api/kiosk?gate=23")
    assert east.json()["current"]["plate_number"] == "AA223232"
    assert east.json()["selectedGateName"] == "East Exit 1"


def test_kiosk_keeps_unassigned_pending_on_default_gate(client: TestClient, db) -> None:
    login(client)
    session_id = _park_and_exit(client, "AA220202", "23")
    from app.models import ParkingSession

    session = db.get(ParkingSession, session_id)
    session.exit_passage_id = None
    db.commit()
    default = client.get("/api/kiosk")
    assert default.json()["selectedGateName"] == "East Exit 1"
    assert default.json()["current"]["plate_number"] == "AA220202"
    west = client.get("/api/kiosk?gate=731")
    current = west.json()["current"]
    assert current is None or current.get("plate_number") != "AA220202"


def test_sessions_status_filter_and_exit_tab(client: TestClient) -> None:
    login(client)
    parked = client.post("/api/admin/entry", json={"plate_number": "AA111111", "passage_id": "21"})
    assert parked.status_code == 200, parked.text
    _park_and_exit(client, "AA222222", "23")
    filtered = client.get("/api/admin/parking-sessions?status=parked&search=AA111111")
    assert filtered.status_code == 200
    assert [item["plate_number"] for item in filtered.json()["items"]] == ["AA111111"]
    exit_tab = client.get("/api/admin/parking-sessions?tab=exit")
    plates = [item["plate_number"] for item in exit_tab.json()["items"]]
    assert "AA222222" in plates
    assert "AA111111" not in plates
    row = next(item for item in exit_tab.json()["items"] if item["plate_number"] == "AA222222")
    assert row["entry_open_label"]
    assert "entry_passage_name" in row


def test_session_show_includes_dossier_fields(client: TestClient) -> None:
    login(client)
    created = client.post(
        "/api/admin/subscriptions",
        json={"plate_number": "AA467001", "subscription_plan_id": 1, "holder_name": "Marta", "holder_phone": "0911000000", "starts_at": "2026-12-24", "ends_at": "2027-01-23"},
    )
    assert created.status_code == 200, created.text
    entry = client.post("/api/admin/entry", json={"plate_number": "AA467001", "passage_id": "21"})
    session_id = entry.json()["session"]["id"]
    show = client.get(f"/api/admin/parking-sessions/{session_id}")
    assert show.status_code == 200, show.text
    session = show.json()["session"]
    assert session["id"] == session_id
    assert session["subscription_holder"] == "Marta"
    assert session["subscription_plan"]
    assert "prepay_id" in session
    assert session["entry_open_label"]


def test_subscriptions_include_holder_and_pagination(client: TestClient) -> None:
    login(client)
    created = client.post(
        "/api/admin/subscriptions",
        json={"plate_number": "AA880011", "subscription_plan_id": 1, "holder_name": "Hana", "holder_phone": "0911222333", "starts_at": "2026-12-24", "ends_at": "2027-01-23"},
    )
    assert created.status_code == 200, created.text
    listed = client.get("/api/admin/subscriptions?search=AA880011")
    assert listed.status_code == 200, listed.text
    payload = listed.json()
    assert payload["total"] >= 1
    assert payload["page"] == 1
    row = payload["subscriptions"][0]
    assert row["holder_name"] == "Hana"
    assert row["holder_phone"] == "0911222333"
    assert row["issued_by"]
    assert row["starts_at"]
    assert row["price_formatted"]


def test_settings_exposes_gate_mode_and_anpr_flag(client: TestClient) -> None:
    login(client)
    settings = client.get("/api/admin/settings")
    assert settings.status_code == 200, settings.text
    payload = settings.json()
    assert payload["gateMode"] == "mock"
    assert payload["anprEnabled"] is False


def test_exit_desk_exposes_pay_panel_fields(client: TestClient) -> None:
    login(client)
    session_id = _park_and_exit(client, "AA399888", "23")
    desk = client.get("/api/admin/exit-desk")
    assert desk.status_code == 200, desk.text
    payload = desk.json()
    assert payload["canPay"] is True
    vehicle = next(item for item in payload["vehicles"] if item.get("id") == session_id)
    assert vehicle["can_pay"] is True
    assert vehicle["group_passage_id"] == "23"
    assert "exit_auto_open" in vehicle
