"""Interactively create the first local administrator without default credentials."""

import getpass
import sys

from app.security.auth import create_initial_admin


def main() -> int:
    username = input("Admin username: ").strip()
    password = getpass.getpass("Admin password (12+ characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        print("Passwords do not match.", file=sys.stderr)
        return 1
    try:
        principal = create_initial_admin(username, password)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Created administrator account {principal.username!r}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
