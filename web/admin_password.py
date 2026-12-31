"""Print the ``ADMIN_PASSWORD_HASH`` line for ``deploy/.env``: ``python -m web.admin_password``.

The owner runs it and types the password twice (no echo). Only the hash is
printed, single-quoted so Docker Compose does not read its ``$`` signs as
variables. Imports nothing from the web app.
"""

import getpass
import sys

from web.admin.passwords import hash_password

MIN_PASSWORD_CHARS = 12


def main() -> int:
	"""Ask for the password twice, then print the line to copy into ``.env``.

	:return: process exit code (0 on success, 1 on refusal)
	:rtype: int
	"""
	try:
		first = getpass.getpass("Admin password: ")
		second = getpass.getpass("Same password again: ")
	except (EOFError, KeyboardInterrupt):
		print("Cancelled.", file=sys.stderr)
		return 1
	if first != second:
		print("Passwords do not match.", file=sys.stderr)
		return 1
	if len(first) < MIN_PASSWORD_CHARS:
		print(f"Password must be at least {MIN_PASSWORD_CHARS} characters.", file=sys.stderr)
		return 1
	print(f"ADMIN_PASSWORD_HASH='{hash_password(first)}'")
	print("Copy this line into deploy/.env, then restart the site.", file=sys.stderr)
	return 0


if __name__ == "__main__":
	sys.exit(main())
