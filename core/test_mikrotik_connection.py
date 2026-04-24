import socket
import sys

def test_connection(host, port, timeout=5):
    """Test basic socket connection to MikroTik"""
    try:
        print(f"Attempting to connect to {host}:{port}...")
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        result = sock.connect_ex((host, port))
        sock.close()
        
        if result == 0:
            print(f"✓ SUCCESS: Connected to {host}:{port}")
            return True
        else:
            print(f"✗ FAILED: Could not connect to {host}:{port}")
            print(f"  Error code: {result}")
            return False
    except socket.timeout:
        print(f"✗ TIMEOUT: Connection to {host}:{port} timed out")
        return False
    except Exception as e:
        print(f"✗ ERROR: {e}")
        return False

# Test connection
if __name__ == "__main__":
    MIKROTIK_IP = "154.159.238.89"
    MIKROTIK_PORT = 8728
    
    test_connection(MIKROTIK_IP, MIKROTIK_PORT)
    
    # Also try SSL port
    print("\nTrying SSL port...")
    test_connection(MIKROTIK_IP, 8729)