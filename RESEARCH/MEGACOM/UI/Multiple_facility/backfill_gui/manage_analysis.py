import argparse
from batch_common import options, bounds, pairs
from rule_batch import connect_db


def main():
    p = argparse.ArgumentParser()
    options(p)
    p.add_argument('--action', choices=['count', 'delete'], required=True)
    p.add_argument('--expected', type=int)
    p.add_argument('--delete-alarm', action='store_true')
    p.add_argument('--expected-alarm', type=int)
    a = p.parse_args()
    lo, hi = bounds(p, a)
    try:
        selected = pairs(a.comcode, a.device_id)
    except ValueError as exc:
        p.error(str(exc))
    where = '(comcode, deviceId) IN (' + ','.join(['(%s,%s)']*len(selected)) + ') AND input_time >= %s AND input_time < %s'
    params = (*[v for pair in selected for v in pair], lo, hi)
    conn = connect_db()
    cur = conn.cursor()
    try:
        if a.action == 'count':
            for table in ('ai_data', 'ai_analysis'):
                cur.execute('SELECT COUNT(*) FROM '+table+' WHERE '+where, params)
                print(f'{table}: {cur.fetchone()[0]}', flush=True)
            alarm_where = where.replace('input_time', 'alarm_dt')
            cur.execute('SELECT COUNT(*) FROM ai_alarm WHERE '+alarm_where, params)
            print(f'ai_alarm: {cur.fetchone()[0]}', flush=True)
        else:
            targets = [('ai_analysis', where, a.expected)]
            if a.delete_alarm:
                targets.append(('ai_alarm', where.replace('input_time', 'alarm_dt'), a.expected_alarm))
            if any(n is None or n < 0 for _, _, n in targets) or not any(n > 0 for _, _, n in targets):
                raise ValueError('Valid expected counts required')
            for table, _, _ in targets:
                cur.execute('SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s', (table,))
                row = cur.fetchone()
                if not row or row[0].upper() != 'INNODB':
                    raise RuntimeError(f'Deletion requires InnoDB: {table}')
            deleted = {}
            for table, condition, expected in reversed(targets):
                cur.execute('DELETE FROM '+table+' WHERE '+condition, params)
                n = cur.rowcount
                if n != expected:
                    raise RuntimeError(f'{table}: expected {expected}, actual {n}; rolled back')
                deleted[table] = n
            conn.commit()
            for table, n in deleted.items():
                print(f'Deleted {table}: {n}', flush=True)
    finally:
        conn.rollback()
        cur.close()
        conn.close()

if __name__ == '__main__':
    main()
