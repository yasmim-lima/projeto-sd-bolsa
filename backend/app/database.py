from os import getenv
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import sessionmaker

# Banco SQLite de usuários (cadastro e login). Por padrão fica na pasta backend;
# BOLSA_USERS_DB permite colocá-lo num volume, junto do banco do mercado, para
# que as contas sobrevivam à recriação do contêiner.
USERS_DB = getenv("BOLSA_USERS_DB", "./sql_app.db")
Path(USERS_DB).parent.mkdir(parents=True, exist_ok=True)
SQLALCHEMY_DATABASE_URL = f"sqlite:///{USERS_DB}"

engine = create_engine(
    SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False}
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()