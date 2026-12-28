import sys

from sqlalchemy import update

from app.config import database_url_from_environment
from app.database import Database
from app.domain import EmailAddress
from app.models import UserRecord


def grant_writer(database: Database, email: EmailAddress) -> bool:
    statement = update(UserRecord).where(UserRecord.email == str(email)).values(can_write=True)
    with database.session() as session:
        result = session.execute(statement)
        session.commit()
    return result.rowcount == 1


def main(arguments: list[str]) -> int:
    database = Database(database_url_from_environment())
    granted = grant_writer(database, EmailAddress(arguments[0]))
    database.dispose()
    print("write permission granted" if granted else "user not found")
    return 0 if granted else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
