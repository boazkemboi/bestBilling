import routeros_api

ROUTER_IP = "192.168.88.1"
USERNAME = "admin"
PASSWORD = "yourpassword"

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
    hotspot.set(name=username, disabled='no')


def disable_user(username):
    api = get_connection()
    hotspot = api.get_resource('/ip/hotspot/user')
    hotspot.set(name=username, disabled='yes')