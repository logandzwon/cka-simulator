"""AMD64 Skopeo cache implementation using the existing archive metadata contract."""
import json
import uuid
from . import lab

def ensure_images(cache,images,*,populate_only=False):
    present=cache.load_nodes()
    for image,nodes in images.items():
        image=cache.canonical(image)
        targets=tuple(nodes)
        if not targets or any(n not in lab.NODES for n in targets): raise ValueError("Invalid exam cache targets")
        archive=cache.valid_archive(image)
        if archive is None:
            cache.CACHE.mkdir(parents=True,exist_ok=True)
            archive,meta=cache.cache_paths(image)
            temp=archive.with_name(archive.name+"."+uuid.uuid4().hex+".partial")
            temp_meta=meta.with_name(meta.name+".partial")
            try:
                print("AMD64 cache miss:",image,flush=True)
                lab.run(["skopeo","--override-os","linux","--override-arch","amd64","copy","--retry-times","3","docker://"+image,"docker-archive:"+str(temp)+":"+image],timeout=900)
                if not temp.stat().st_size: raise RuntimeError("Empty Skopeo archive")
                temp_meta.write_text(json.dumps({"image":image,"platform":cache.PLATFORM,"bytes":temp.stat().st_size,"sha256":cache.sha256(temp)},indent=2))
                temp.replace(archive); temp_meta.replace(meta)
            finally:
                temp.unlink(missing_ok=True); temp_meta.unlink(missing_ok=True)
        else: print("AMD64 cache hit:",image,flush=True)
        if not populate_only:
            for n in targets:
                if image not in present[n]:
                    cache.import_image(n,image,archive)
                    present[n].add(image)
