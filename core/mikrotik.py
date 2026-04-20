import routeros_api

ROUTER_IP = "192.168.88.1"
USERNAME = "admin"
PASSWORD = "11227711"

def get_connection():
    connection = routeros_api.RouterOsApiPool(
        ROUTER_IP,
        username=USERNAME,
        password=PASSWORD,
        plaintext_login=True
    )
    return connection.get_api()


def enable_user(username):
    api = get_connection()
    hotspot = api.get_resource('/ip/hotspot/user')
    users = api.get_resource('/ip/hotspot/user')

    users.update(
        id=username,
        disabled="false"
    )


def enable_user(username):
    api = get_connection()
    users = api.get_resource('/ip/hotspot/user')

    user = users.get(name=username)
    if user:
        users.set(id=user[0]['id'], disabled="false")

def disable_user(username):
    api = get_connection()
    users = api.get_resource('/ip/hotspot/user')

    # Find user by name
    user_list = users.get(name=username)

    if not user_list:
        print(f"User {username} not found")
        return False

    user_id = user_list[0]['id']

    # Disable user
    users.set(
        id=user_id,
        disabled="true"
    )

    print(f"User {username} disabled successfully")
    return True        