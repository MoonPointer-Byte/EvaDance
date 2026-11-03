"""Pure identity helpers shared by the HTTP service and the standalone runner."""
import hashlib
import json
from urllib.parse import urlsplit,urlunsplit

def canonical_url(value):
    try:
        u=urlsplit(str(value or '').strip())
        if u.scheme.lower() not in ('http','https') or not u.hostname or u.username or u.password:return None
        return urlunsplit((u.scheme.lower(),u.netloc,u.path,u.query,''))
    except ValueError:return None

def asset_key(item):
    if item.get('platform')=='xmp' and item.get('local_id'):
        values=['xmp',item.get('metadata_scope'),str(item['local_id']),item.get('md5_file_id')]
        return 'xmp:'+hashlib.sha256(json.dumps(values,ensure_ascii=False).encode()).hexdigest()
    return 'url:'+hashlib.sha256(str(canonical_url(item.get('video_url')) or '').encode()).hexdigest()

def records_for_input(records,path):
    key=canonical_url(path) or str(path)
    return [r for r in records if (canonical_url(r.get('input_path') or r.get('video_url')) or r.get('input_path'))==key]

def expand_results(results,records):
    """Shared bytes may be assessed once, but never collapse distinct Local IDs."""
    out=[]
    for result in results:
        matches=records_for_input(records,result.get('path'))
        if not matches:out.append(result);continue
        for item in matches:
            out.append(dict(result,asset_key=item['asset_key'],local_id=item.get('local_id'),
                            original_filename=item.get('original_filename'),
                            file=item.get('original_filename') or result.get('file'),material_identity=item))
    return out
