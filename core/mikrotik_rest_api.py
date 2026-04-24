import requests
import json
from requests.auth import HTTPBasicAuth

def get_mikrotik_status(host, username, password):
    """Get MikroTik status via REST API"""
    
    try:
        # Get system identity
        url = f"https://{host}/rest/system/identity"
        response = requests.get(
            url,
            auth=HTTPBasicAuth(username, password),
            verify=False,  # Only for testing, use verify=True in production
            timeout=10
        )
        
        if response.status_code == 200:
            data = response.json()
            print("✓ SUCCESS: Connected via REST API")
            print(json.dumps(data, indent=2))
            return True
        else:
            print(f"✗ ERROR: Status code {response.status_code}")
            print(response.text)
            return False
            
    except requests.exceptions.ConnectionError:
        print("✗ ERROR: Could not connect to REST API")
        return False
    except Exception as e:
        print(f"✗ ERROR: {e}")
        return False

# Test
if __name__ == "__main__":
    get_mikrotik_status(
        host="154.159.238.89",
        username="admin",
        password="11227711"
    )