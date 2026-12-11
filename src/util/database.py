from __future__ import annotations

# -# Import Packages #-#
import sqlite3
import sys


# -# Database Class #-#
class Database:
    def __init__(self, name) -> None:
        self.name = name
        self.connection: sqlite3.Connection | None = None  # opened by connect()

    def connect(self) -> bool:
        try:
            self.connection = sqlite3.connect(("databases/" + self.name + ".db"))

        except Exception as error:
            print("==> Failed to connect to database!", error)

            return False

        else:
            return True

    def get_cursor(self) -> sqlite3.Cursor:
        assert self.connection is not None, "connect() first"
        return self.connection.cursor()

    def execute(self, sql) -> sqlite3.Cursor:
        try:
            return self.get_cursor().execute(sql)

        except Exception as error:
            print("An error occurred during execute sql code:", error)

            return sys.exit()

    def commit(self) -> None:
        assert self.connection is not None, "connect() first"
        self.connection.commit()

    def disconnect(self) -> None:
        assert self.connection is not None, "connect() first"
        self.connection.close()
