from backend_api.database import SessionLocal
from sqlalchemy import text, inspect
db=SessionLocal()
insp=inspect(db.bind)
tables=[t for t in insp.get_table_names() if 'sync' in t.lower() or 'env' in t.lower()]
print('tables', tables)
for t in tables:
    cols=[c['name'] for c in insp.get_columns(t)]
    print(t, cols)
# try client config
for t in tables:
    try:
        rows=db.execute(text(f'SELECT * FROM {t} LIMIT 5')).mappings().all()
        print('---', t)
        for r in rows:
            d=dict(r)
            # redact secrets
            for k in list(d):
                if any(x in k.lower() for x in ['key','secret','token','password','hash']):
                    v=d[k]
                    d[k]=('SET:'+str(v)[:6]+'...') if v else None
            print(d)
    except Exception as e:
        db.rollback(); print(t, e)
