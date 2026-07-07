#!/usr/bin/env python3
import os
import sys
import tomllib
from pathlib import Path
from neo_api_client import NeoAPI

def load_local_toml(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)

def write_local_toml(path: Path, current_data: dict, kotak_patch: dict):
    # Read the file lines to preserve comments/whitespace
    lines = path.read_text().splitlines() if path.exists() else []
    
    # Check if [kotak] exists in lines
    kotak_index = -1
    for idx, line in enumerate(lines):
        if line.strip() == "[kotak]":
            kotak_index = idx
            break
            
    new_lines = []
    if kotak_index != -1:
        # Keep everything up to [kotak]
        new_lines.extend(lines[:kotak_index])
    else:
        new_lines.extend(lines)
        if new_lines and new_lines[-1].strip():
            new_lines.append("")
            
    # Append the updated [kotak] block
    new_lines.append("[kotak]")
    new_lines.append(f'client_id = "{kotak_patch.get("client_id", "")}"')
    new_lines.append(f'access_token = "{kotak_patch.get("access_token", "")}"')
    new_lines.append(f'session_id = "{kotak_patch.get("session_id", "")}"')
    new_lines.append(f'consumer_key = "{kotak_patch.get("consumer_key", "")}"')
    new_lines.append(f'api_base_url = "{kotak_patch.get("api_base_url", "https://napi.kotaksecurities.com/")}"')
    new_lines.append(f'server_id = "{kotak_patch.get("server_id", "1")}"')
    
    path.write_text("\n".join(new_lines) + "\n")

def main():
    config_path = Path("/Users/sajal/Documents/AlgoPine/india_momentum/local.toml")
    config = load_local_toml(config_path)
    kotak_cfg = config.get("kotak", {})
    
    print("=== Kotak Neo API Dynamic Login Helper ===")
    
    consumer_key = kotak_cfg.get("consumer_key", "").strip()
    if not consumer_key:
        consumer_key = input("Enter Kotak Consumer Key (Authorization token from Developer portal): ").strip()
    else:
        print(f"Using Consumer Key from config: {consumer_key[:8]}...{consumer_key[-8:] if len(consumer_key) > 16 else ''}")
        
    ucc = kotak_cfg.get("client_id", "").strip()
    if not ucc:
        ucc = input("Enter Kotak Client ID (UCC): ").strip().upper()
    else:
        print(f"Using UCC: {ucc}")
        
    mobile = input("Enter Registered Mobile Number (with country code, e.g. 919876543210): ").strip()
    mpin = input("Enter 6-digit MPIN: ").strip()
    totp_code = input("Enter current 6-digit TOTP code from your authenticator app: ").strip()
    
    print("\nAttempting login via neo_api_client...")
    try:
        # Initialize client
        client = NeoAPI(
            environment="prod",
            consumer_key=consumer_key,
            access_token=None
        )
        
        # Step 1: Login with TOTP
        print("Sending TOTP login request...")
        login_res = client.totp_login(
            mobile_number=mobile,
            ucc=ucc,
            totp=totp_code
        )
        
        if "error" in login_res:
            print(f"Error logging in: {login_res}")
            sys.exit(1)
            
        print("TOTP login successful.")
        
        # Step 2: Validate MPIN to acquire active Trade session ID (Sid) and edit token
        print("Sending MPIN validation request...")
        val_res = client.totp_validate(mpin=mpin)
        
        if "error" in val_res or val_res.get("status") == "error":
            print(f"Error validating MPIN: {val_res}")
            sys.exit(1)
            
        data = val_res.get("data", {})
        trading_token = data.get("token")  # Active edit token
        session_id = data.get("sid")        # Active session ID
        server_id = str(data.get("hsServerId") or "1")
        base_url = data.get("baseUrl") or "https://napi.kotaksecurities.com/"
        
        if not session_id or not trading_token:
            print(f"Could not retrieve token or sid from response: {val_res}")
            sys.exit(1)
            
        print("\nSession validated successfully!")
        print(f"Server ID: {server_id}")
        print(f"Base URL:  {base_url}")
        print(f"Session ID (Sid): {session_id[:10]}...")
        print(f"Auth Token:       {trading_token[:10]}...")
        
        # Save to local.toml
        kotak_patch = {
            "client_id": ucc,
            "access_token": trading_token,
            "session_id": session_id,
            "consumer_key": consumer_key,
            "api_base_url": base_url,
            "server_id": server_id
        }
        
        write_local_toml(config_path, config, kotak_patch)
        print(f"\nSaved updated credentials to {config_path} successfully!")
        print("You can now refresh the performance trades in the dashboard with 'Use saved local credentials' checked.")
        
    except Exception as e:
        print(f"\nAn error occurred during authentication: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
