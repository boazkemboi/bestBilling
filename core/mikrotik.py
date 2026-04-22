import routeros_api

ROUTER_IP = "d11b0d99e88d.sn.mynetname.net"
USERNAME = "admin"
PASSWORD = "11227711"


# -------------------------
# CONNECT TO MIKROTIK
# -------------------------
def get_connection():
    connection = routeros_api.RouterOsApiPool(
        ROUTER_IP,
        username=USERNAME,
        password=PASSWORD,
        plaintext_login=True
    )
    return connection.get_api()


# -------------------------
# CREATE USER (IMPORTANT FOR YOUR SYSTEM)
# -------------------------
def create_user(username, password, profile="default"):
    api = get_connection()
    users = api.get_resource('/ip/hotspot/user')

    users.add(
        name=username,
        password=password,
        profile=profile,
        disabled="false"
    )


# -------------------------
# ENABLE USER
# -------------------------
def enable_user(username):
    api = get_connection()
    users = api.get_resource('/ip/hotspot/user')

    user_list = users.get(name=username)

    if not user_list:
        print(f"[MIKROTIK] User {username} not found")
        return False

    user_id = user_list[0]['id']

    users.set(
        id=user_id,
        disabled="false"
    )

    print(f"[MIKROTIK] User {username} enabled")
    return True


# -------------------------
# DISABLE USER
# -------------------------
def disable_user(username):
    api = get_connection()
    users = api.get_resource('/ip/hotspot/user')

    user_list = users.get(name=username)

    if not user_list:
        print(f"[MIKROTIK] User {username} not found")
        return False

    user_id = user_list[0]['id']

    users.set(
        id=user_id,
        disabled="true"
    )

    print(f"[MIKROTIK] User {username} disabled")
    return True