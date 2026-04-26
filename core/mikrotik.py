import routeros_api

ROUTER_IP = "139.180.208.222"
USERNAME = "admin"
PASSWORD = "11227711"
PORT = 8728


# -------------------------
# CONNECT TO MIKROTIK
# -------------------------
def get_connection():
    try:
        connection = routeros_api.RouterOsApiPool(
            ROUTER_IP,
            username=USERNAME,
            password=PASSWORD,
            port=PORT,
            plaintext_login=True,
            timeout=5
        )
        return connection.get_api()
    except Exception as e:
        print(f"[MIKROTIK ERROR] Connection failed: {e}")
        return None


# -------------------------
# CHECK IF USER EXISTS
# -------------------------
def hotspot_user_exists(username):
    api = get_connection()
    if not api:
        print("[MIKROTIK] Skipped check user")
        return False

    try:
        users = api.get_resource('/ip/hotspot/user')
        user_list = users.get(name=username)
        return len(user_list) > 0
    except Exception as e:
        print(f"[MIKROTIK ERROR] hotspot_user_exists: {e}")
        return False


# -------------------------
# CREATE USER
# -------------------------
def create_user(username, password, profile="default"):
    api = get_connection()
    if not api:
        print("[MIKROTIK] Skipped create_user")
        return False

    try:
        users = api.get_resource('/ip/hotspot/user')

        # avoid duplicate creation
        if hotspot_user_exists(username):
            print(f"[MIKROTIK] User {username} already exists")
            return True

        users.add(
            name=username,
            password=password,
            profile=profile,
            disabled="false"
        )

        print(f"[MIKROTIK] User {username} created")
        return True

    except Exception as e:
        print(f"[MIKROTIK ERROR] create_user: {e}")
        return False


# -------------------------
# ENABLE USER
# -------------------------
def enable_user(username, router_id=None):
    api = get_connection()
    if not api:
        print("[MIKROTIK] Skipped enable_user")
        return False

    try:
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

        print(f"[MIKROTIK] User {username} enabled (router {router_id})")
        return True

    except Exception as e:
        print(f"[MIKROTIK ERROR] enable_user: {e}")
        return False


# -------------------------
# DISABLE USER
# -------------------------
def disable_user(username):
    api = get_connection()
    if not api:
        print("[MIKROTIK] Skipped disable_user")
        return False

    try:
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

    except Exception as e:
        print(f"[MIKROTIK ERROR] disable_user: {e}")
        return False


#test on ngrok

