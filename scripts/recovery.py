"""Encrypted PostgreSQL dump and verified restore. No hosted credentials in arguments."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from datetime import datetime, timezone
import psycopg
from psycopg import sql


def hash_file(path):
    with path.open("rb") as stream:
        digest=sha256()
        for chunk in iter(lambda:stream.read(1024*1024),b""):
            digest.update(chunk)
        return digest.hexdigest()


def metadata(conn):
    version=conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    tables=conn.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' AND (tablename LIKE 'rm_%' OR tablename='alembic_version') ORDER BY tablename").fetchall()
    counts={}
    for (table,) in tables:
        counts[table]=conn.execute(sql.SQL("SELECT count(*) FROM public.{}").format(sql.Identifier(table))).fetchone()[0]
    return {"version":version,"counts":counts}


def encrypt_command(recipient, target):
    return ["gpg","--batch","--trust-model","always","--recipient",recipient,"--output",str(target),"--encrypt"]


def backup(args):
    if not re.fullmatch(r"[0-9A-Fa-f]{40,64}",args.recipient):
        raise ValueError("Use a impressão digital completa da chave pública previamente conferida.")
    target=args.directory
    target.mkdir(mode=0o700,parents=False,exist_ok=False)
    dump=target/"database.dump.gpg"
    manifest=target/"manifest.json.gpg"
    try:
        with psycopg.connect("") as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            snapshot=conn.execute("SELECT pg_export_snapshot()").fetchone()[0]
            expected=metadata(conn)
            with subprocess.Popen(["pg_dump","--format=custom","--no-owner","--no-privileges","--snapshot="+snapshot],stdout=subprocess.PIPE) as producer:
                try:
                    subprocess.run(encrypt_command(args.recipient,dump),stdin=producer.stdout,check=True)
                finally:
                    producer.stdout.close()
                if producer.wait()!=0:
                    raise RuntimeError("pg_dump falhou.")
        expected.update(created_at=datetime.now(timezone.utc).isoformat(),cipher_sha256=hash_file(dump))
        subprocess.run(encrypt_command(args.recipient,manifest),input=json.dumps(expected).encode(),check=True)
        print("Backup cifrado criado; manifesto e SHA-256 registrados. Ensaie a restauração.")
    except BaseException:
        for file in (dump,manifest):
            file.unlink(missing_ok=True)
        target.rmdir()
        raise


def restore(args):
    if not re.fullmatch(r"[A-Za-z0-9_]+(?:_restore_test|_recovery)",args.confirm_target):
        raise ValueError("Destino deve ser isolado, com sufixo _restore_test ou _recovery.")
    dump=args.directory/"database.dump.gpg"
    manifest=args.directory/"manifest.json.gpg"
    expected=json.loads(subprocess.check_output(["gpg","--batch","--decrypt",str(manifest)]))
    if hash_file(dump)!=expected["cipher_sha256"]:
        raise ValueError("Hash do arquivo cifrado não confere.")
    with psycopg.connect("") as conn:
        current=conn.execute("SELECT current_database()").fetchone()[0]
        if current!=args.confirm_target:
            raise ValueError("Banco conectado não corresponde ao destino confirmado.")
        if conn.execute("SELECT count(*) FROM pg_tables WHERE schemaname='public'").fetchone()[0]:
            raise ValueError("Destino contém tabelas; restauração recusada.")
    # Check the whole encrypted stream before any writes. The second pass
    # restores within a single transaction; never --clean or overwrite data.
    with open(os.devnull,"wb") as sink:
        subprocess.run(["gpg","--batch","--decrypt",str(dump)],stdout=sink,check=True)
    with subprocess.Popen(["gpg","--batch","--decrypt",str(dump)],stdout=subprocess.PIPE) as producer:
        try:
            subprocess.run(["pg_restore","--dbname="+args.confirm_target,"--single-transaction","--exit-on-error","--no-owner","--no-privileges"],stdin=producer.stdout,check=True)
        finally:
            producer.stdout.close()
        if producer.wait()!=0:
            raise RuntimeError("Falha na leitura cifrada. Não promova o banco.")
    with psycopg.connect("") as conn:
        actual=metadata(conn)
    if actual!={"version":expected["version"],"counts":expected["counts"]}:
        raise RuntimeError("Contagem ou migration diverge; não promova o banco restaurado.")
    print("Restauração verificada: versão Alembic e contagens das tabelas coincidem.")


def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    commands=parser.add_subparsers(dest="action",required=True)
    save=commands.add_parser("backup")
    save.add_argument("directory",type=Path)
    save.add_argument("--recipient",required=True)
    load=commands.add_parser("restore")
    load.add_argument("directory",type=Path)
    load.add_argument("--confirm-target",required=True)
    args=parser.parse_args()
    if not os.getenv("PGSERVICE") and not os.getenv("PGDATABASE"):
        parser.error("Configure PGSERVICE ou PGDATABASE do ambiente autorizado.")
    if args.action=="backup":
        backup(args)
    else:
        restore(args)


if __name__=="__main__":
    try:
        main()
    except Exception as error:
        # Avoid emitting DSNs, row contents or credentials.
        print("Recuperação interrompida:",type(error).__name__,file=sys.stderr)
        sys.exit(1)
