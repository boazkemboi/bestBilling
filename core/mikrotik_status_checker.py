import socket
import json
from datetime import datetime
import sys

class MikroTikAPI:
    """MikroTik RouterOS API Client"""

    def __init__(self, host, username, password, port=8728, use_ssl=False):
        self.host = '154.159.238.89'
        self.username = 'fela'
        self.password = '1234'
        self.port = '8728'
        #self.use_ssl = use_ssl
        self.socket = None
        self.current_tag = 0

    def connect(self):
        """Connect to MikroTik API"""
        try:
            self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.socket.connect((self.host, self.port))
            print(f"Connected to MikroTik at {self.host}:{self.port}")
            return True
        except Exception as e:
            print(f"Connection error: {e}")
            return False

    def disconnect(self):
        """Disconnect from MikroTik"""
        if self.socket:
            self.socket.close()
            print("Disconnected from MikroTik")

    def encode_length(self, length):
        """Encode length for MikroTik API protocol"""
        if length < 0x80:
            return bytes([length])
        elif length < 0x4000:
            return bytes([(length >> 8) | 0x80, length & 0xFF])
        elif length < 0x200000:
            return bytes([(length >> 16) | 0xC0, (length >> 8) & 0xFF, length & 0xFF])
        elif length < 0x10000000:
            return bytes([(length >> 24) | 0xE0, (length >> 16) & 0xFF, (length >> 8) & 0xFF, length & 0xFF])
        else:
            return bytes([0xF0, (length >> 24) & 0xFF, (length >> 16) & 0xFF, (length >> 8) & 0xFF, length & 0xFF])

    def decode_length(self, socket_file):
        """Decode length from MikroTik API protocol"""
        first_byte = socket_file.read(1)
        if not first_byte:
            return None

        first = ord(first_byte)
        if (first & 0x80) == 0x00:
            return first
        elif (first & 0xC0) == 0x80:
            second = socket_file.read(1)
            return ((first & ~0xC0) << 8) + ord(second)
        elif (first & 0xE0) == 0xC0:
            second = socket_file.read(1)
            third = socket_file.read(1)
            return ((first & ~0xE0) << 16) + (ord(second) << 8) + ord(third)
        elif (first & 0xF0) == 0xE0:
            second = socket_file.read(1)
            third = socket_file.read(1)
            fourth = socket_file.read(1)
            return ((first & ~0xF0) << 24) + (ord(second) << 16) + (ord(third) << 8) + ord(fourth)
        elif first == 0xF0:
            second = socket_file.read(1)
            third = socket_file.read(1)
            fourth = socket_file.read(1)
            fifth = socket_file.read(1)
            return (ord(second) << 24) + (ord(third) << 16) + (ord(fourth) << 8) + ord(fifth)

    def send_command(self, command, arguments=None):
        """Send command to MikroTik API"""
        if not self.socket:
            print("Not connected to MikroTik")
            return None

        self.current_tag += 1

        # Build command list
        command_list = [command]

        if arguments:
            for key, value in arguments.items():
                command_list.append(f"={key}={value}")

        command_list.append(f".tag={self.current_tag}")

        # Send command
        try:
            for word in command_list:
                encoded_word = word.encode('utf-8')
                length_bytes = self.encode_length(len(encoded_word))
                self.socket.sendall(length_bytes + encoded_word)

            print(f"Sent command: {command}")
            return self.read_response()

        except Exception as e:
            print(f"Error sending command: {e}")
            return None

    def read_response(self):
        """Read response from MikroTik API"""
        response = []
        try:
            while True:
                length = self.decode_length(self.socket)
                if length is None:
                    break

                word = self.socket.recv(length).decode('utf-8')
                response.append(word)

                if word == '!done':
                    break

            return response
        except Exception as e:
            print(f"Error reading response: {e}")
            return None

    def get_interface_status(self):
        """Get interface status"""
        response = self.send_command('/interface/print')
        return self._parse_response(response)

    def get_ip_address(self):
        """Get IP addresses"""
        response = self.send_command('/ip/address/print')
        return self._parse_response(response)

    def get_hotspot_users(self):
        """Get active hotspot users"""
        response = self.send_command('/ip/hotspot/user/print')
        return self._parse_response(response)

    def get_hotspot_active(self):
        """Get active hotspot sessions"""
        response = self.send_command('/ip/hotspot/active/print')
        return self._parse_response(response)

    def get_system_identity(self):
        """Get system identity"""
        response = self.send_command('/system/identity/print')
        return self._parse_response(response)

    def _parse_response(self, response):
        """Parse API response into dictionaries"""
        if not response:
            return []

        result = []
        current = {}

        for line in response:
            if line == '!done':
                if current:
                    result.append(current)
                break
            elif line.startswith('='):
                key, value = line[1:].split('=', 1)
                current[key] = value
            elif line == '.tag=':
                if current:
                    result.append(current)
                current = {}

        return result