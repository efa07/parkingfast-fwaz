SYSTEM_ROLES = ["super_admin", "manager", "operator"]

PERMISSION_MODULES = [
    {"key": "dashboard", "label": "Dashboard", "permissions": [{"name": "dashboard.view", "label": "View"}]},
    {
        "key": "sessions",
        "label": "Vehicles",
        "permissions": [
            {"name": "sessions.view", "label": "View"},
            {"name": "sessions.manage", "label": "Manage"},
        ],
    },
    {
        "key": "payments",
        "label": "Payments",
        "permissions": [
            {"name": "payments.collect", "label": "Collect"},
            {"name": "payments.manage", "label": "Manage"},
        ],
    },
    {
        "key": "subscriptions",
        "label": "Subscriptions",
        "permissions": [
            {"name": "subscriptions.view", "label": "View"},
            {"name": "subscriptions.manage", "label": "Manage"},
        ],
    },
    {
        "key": "anpr",
        "label": "ANPR",
        "permissions": [
            {"name": "anpr.view", "label": "View"},
            {"name": "anpr.manage", "label": "Manage"},
        ],
    },
    {"key": "rates", "label": "Rates", "permissions": [{"name": "rates.manage", "label": "Manage"}]},
    {
        "key": "gate",
        "label": "Gate",
        "permissions": [
            {"name": "gate.view", "label": "View"},
            {"name": "gate.manage", "label": "Manage"},
            {"name": "gate.open_entry", "label": "Open entry"},
            {"name": "gate.control_all", "label": "Control all"},
            {"name": "gate.control_booth", "label": "Control booth"},
        ],
    },
    {"key": "ops", "label": "Ops", "permissions": [{"name": "settings.manage", "label": "Manage"}]},
    {"key": "users", "label": "Users", "permissions": [{"name": "users.manage", "label": "Manage"}]},
    {"key": "roles", "label": "Roles", "permissions": [{"name": "roles.manage", "label": "Manage"}]},
    {
        "key": "reports",
        "label": "Reports",
        "permissions": [
            {"name": "reports.view", "label": "View"},
            {"name": "reports.export", "label": "Export"},
        ],
    },
    {"key": "audit", "label": "Audit", "permissions": [{"name": "audit.view", "label": "View"}]},
]

MANAGER_PERMISSIONS = [
    "dashboard.view",
    "sessions.view",
    "sessions.manage",
    "payments.collect",
    "payments.manage",
    "subscriptions.view",
    "subscriptions.manage",
    "anpr.view",
    "anpr.manage",
    "rates.manage",
    "gate.view",
    "gate.manage",
    "gate.open_entry",
    "gate.control_all",
    "settings.manage",
    "users.manage",
    "reports.view",
    "reports.export",
    "audit.view",
]

OPERATOR_PERMISSIONS = [
    "dashboard.view",
    "sessions.view",
    "payments.collect",
    "subscriptions.view",
    "anpr.view",
    "gate.view",
    "gate.open_entry",
    "gate.control_booth",
    "reports.view",
]


def permission_names() -> list[str]:
    names: list[str] = []
    for module in PERMISSION_MODULES:
        for permission in module["permissions"]:
            names.append(permission["name"])
    return names
