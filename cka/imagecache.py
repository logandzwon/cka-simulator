"""Portable, disposable ARM64 image archive cache for the simulator."""
from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
import subprocess
import time
import tomllib
import uuid
from pathlib import Path

import yaml

from . import lab

CACHE = lab.ROOT / "cache" / "images"
if lab.is_kvm():
    CACHE = CACHE / "amd64"
PLATFORM = "linux/amd64" if lab.is_kvm() else "linux/arm64"
CRI = ("sudo", "crictl", "--runtime-endpoint=unix:///run/containerd/containerd.sock")
CTR = ("sudo", "ctr", "-n", "k8s.io", "images")


def canonical(image):
    """Use the same fully-qualified references that CRI stores."""
    image = image.strip()
    if not image or any(x.isspace() for x in image):
        raise ValueError(f"Invalid image reference: {image!r}")
    first = image.split("/")[0]
    if "/" not in image or not ("." in first or ":" in first or first == "localhost"):
        image = "docker.io/" + ("library/" if "/" not in image else "") + image
    if image.startswith("docker.io/"):
        repository = image[len("docker.io/"):]
        if "/" not in repository:
            image = "docker.io/library/" + repository
    return image


def cache_paths(image):
    ref = canonical(image)
    key = hashlib.sha256(f"{PLATFORM}:{ref}".encode()).hexdigest()
    return CACHE / (key + ".tar"), CACHE / (key + ".json")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for buf in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(buf)
    return digest.hexdigest()


def valid_archive(image):
    archive, meta = cache_paths(image)
    try:
        data = json.loads(meta.read_text())
        if (data["image"] == canonical(image) and data["platform"] == PLATFORM
                and data["bytes"] == archive.stat().st_size
                and data["bytes"] > 0 and data["sha256"] == sha256(archive)):
            return archive
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def guest_images(node):
    return set(lab.output(node, *CTR, "ls", "-q", timeout=60).splitlines())


def pull(node, image):
    for attempt in range(3):
        try:
            lab.guest(node, *CRI, "pull", image, capture=True, timeout=360)
            return
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or "") + (exc.stdout or "")
            if attempt == 2 or not any(x in detail.lower() for x in
                    ("429", "too many requests", "503", "502", "timeout", "temporarily unavailable")):
                raise
            delay = (20, 60)[attempt]
            print(f"Registry temporarily unavailable; waiting {delay}s for {image}", flush=True)
            time.sleep(delay)


def export_image(node, image):
    CACHE.mkdir(parents=True, exist_ok=True)
    archive, meta = cache_paths(image)
    temp = archive.with_name(archive.name + "." + uuid.uuid4().hex + ".partial")
    temp_meta = temp.with_suffix(".json.partial")
    remote = "/tmp/cka-image-" + uuid.uuid4().hex + ".tar"
    try:
        lab.guest(node, *CTR, "export", "--platform", PLATFORM, remote, image, timeout=360)
        lab.guest(node, "sudo", "chmod", "0644", remote, timeout=30)
        lab.lima("copy", f"{lab.name(node)}:{remote}", temp, timeout=360)
        size = temp.stat().st_size
        if not size:
            raise RuntimeError(f"Empty exported archive for {image}")
        data = {"image": image, "platform": PLATFORM, "bytes": size, "sha256": sha256(temp)}
        temp_meta.write_text(json.dumps(data, indent=2) + "\n")
        temp.replace(archive)
        temp_meta.replace(meta)
    finally:
        with contextlib.suppress(Exception):
            lab.guest(node, "sudo", "rm", "-f", remote, capture=True, check=False, timeout=30)
        temp.unlink(missing_ok=True)
        temp_meta.unlink(missing_ok=True)
    return archive



def download_archive(image):
    image = canonical(image)
    CACHE.mkdir(parents=True, exist_ok=True)
    archive, meta = cache_paths(image)

    temp = archive.with_name(
        archive.name + "." + uuid.uuid4().hex + ".partial"
    )

    try:
        lab.run([
            "skopeo",
            "--override-os", "linux",
            "--override-arch", "arm64",
            "copy",
            "--retry-times", "3",
            f"docker://{image}",
            f"docker-archive:{temp}:{image}"
        ], timeout=600)

        size = temp.stat().st_size
        if not size:
            raise RuntimeError(f"Empty archive for {image}")

        metadata = {
            "image": image,
            "platform": PLATFORM,
            "bytes": size,
            "sha256": sha256(temp)
        }

        temp.replace(archive)
        meta.write_text(json.dumps(metadata, indent=2))

        return archive

    finally:
        temp.unlink(missing_ok=True)


def import_image(node, image, archive):
    remote = "/tmp/cka-image-" + uuid.uuid4().hex + ".tar"
    try:
        lab.lima("copy", archive, f"{lab.name(node)}:{remote}", timeout=360)
        lab.guest(node, *CTR, "import", "--platform", PLATFORM, remote, timeout=360)
        if image not in guest_images(node):
            raise RuntimeError(f"Archive import did not create {image} on {node}")
        # Confirm CRI (not just ctr) sees the named image.
        lab.guest(node, *CRI, "inspecti", image, capture=True, timeout=30)
    finally:
        with contextlib.suppress(Exception):
            lab.guest(node, "sudo", "rm", "-f", remote, capture=True, check=False, timeout=30)


def load_nodes():
    try:
        return {node: guest_images(node) for node in lab.NODES}
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        raise RuntimeError("Image cache warm needs the four running simulator nodes. "
                           "If the lab was destroyed, run cka provision to recreate and refill it.") from exc


def ensure_images(images, *, populate_only=False):
    """images maps a known image reference to the nodes that need it.

    Reuse a local archive or an existing official image on any exam node.
    Only pull upstream when no usable copy exists. No production access.
    """
    present = load_nodes()
    for image, nodes in images.items():
        image = canonical(image)
        targets = tuple(nodes)
        if not targets or any(node not in lab.NODES for node in targets):
            raise ValueError("Cache targets must be explicit simulator nodes")
        archive = valid_archive(image)
        if archive is None:
            # Prefer existing images (including today's successful provisioning).
            sources = [n for n in lab.NODES if image in present[n]]
            for source in sources:
                print(f"Cache save: {image} from {source}", flush=True)
                try:
                    archive = export_image(source, image)
                    break
                except subprocess.CalledProcessError:
                    print(f"Existing image on {source} could not be exported.", flush=True)
                    present[source].discard(image)
            if archive is None:
                print(f"Cache miss: downloading {image} with Skopeo", flush=True)
                archive = download_archive(image)
        else:
            print(f"Cache hit: {image}", flush=True)
        if not populate_only:
            for node in targets:
                if image not in present[node]:
                    print(f"Cache import: {image} -> {node}", flush=True)
                    import_image(node, image, archive)
                    present[node].add(image)


def extract_images(value):
    """Collect only the image values in the trusted, pinned Calico manifest."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "image" and isinstance(item, str):
                yield canonical(item)
            else:
                yield from extract_images(item)
    elif isinstance(value, list):
        for item in value:
            yield from extract_images(item)


def kubeadm_version(node):
    version = lab.output(node, "kubeadm", "version", "-o", "short")
    if not re.fullmatch(r"v\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.\-]+)?", version):
        raise RuntimeError(f"Unexpected kubeadm version: {version}")
    return version


def runtime_pause(node):
    config = tomllib.loads(lab.output(node, "sudo", "containerd", "config", "dump", timeout=60))
    plugins = config.get("plugins", {})
    sandbox = plugins.get("io.containerd.grpc.v1.cri", {}).get("sandbox_image")
    sandbox = sandbox or plugins.get("io.containerd.cri.v1.images", {}).get("pinned_images", {}).get("sandbox")
    if not sandbox:
        raise RuntimeError(f"Cannot identify containerd sandbox image on {node}")
    return canonical(sandbox)


def planned_images():
    """Derive the versioned set instead of hard-coding a release image list."""
    from .questions import NGINX, BUSY
    config = yaml.safe_load(lab.CONFIG.read_text())
    version = kubeadm_version("a-cp")
    if kubeadm_version("b-cp") != version:
        raise RuntimeError("Exam control planes have different kubeadm versions.")
    core = lab.output("a-cp", "kubeadm", "config", "images", "list",
                      "--kubernetes-version", version, timeout=60).splitlines()
    core = [canonical(i) for i in core if i.strip()]
    calico_version = config["calico_version"]
    if not re.fullmatch(r"v\d+\.\d+\.\d+(?:[-.][A-Za-z0-9.\-]+)?", calico_version):
        raise RuntimeError("Invalid Calico version in config.yaml")
    url = f"https://raw.githubusercontent.com/projectcalico/calico/{calico_version}/manifests/calico.yaml"
    raw = lab.output("a-cp", "curl", "-fsSL", url, timeout=120)
    calico = set(extract_images(list(yaml.safe_load_all(raw))))
    if not calico or not core:
        raise RuntimeError("Unable to identify the required kubeadm or Calico images.")
    plan = {}
    def add(image, nodes):
        plan.setdefault(canonical(image), set()).update(nodes)
    for image in core:
        # CoreDNS, kube-proxy and pause may need to run on workers.
        all_nodes = any(p in image for p in ("/coredns/", "/kube-proxy:", "/pause:"))
        add(image, lab.NODES if all_nodes else ("a-cp", "b-cp"))
    for image in sorted(calico):
        add(image, lab.NODES)
    for node in lab.NODES:
        add(runtime_pause(node), (node,))
    for image in (NGINX, BUSY):
        add(image, lab.NODES)
    return {im: tuple(n for n in lab.NODES if n in targets) for im, targets in plan.items()}


def prepare(*, populate_only=False):
    # Fail with a helpful message if the VMs aren't running before querying them.
    load_nodes()
    ensure_images(planned_images(), populate_only=populate_only)
    status()


def status():
    archives = list(CACHE.glob("*.tar"))
    total = sum(p.stat().st_size for p in archives)
    print(f"Image cache: {CACHE}")
    print(f"{len(archives)} archives, {total / 1024**3:.2f} GiB")
    for meta in sorted(CACHE.glob("*.json")):
        try:
            data = json.loads(meta.read_text())
            print(f"  {data['image']} ({data['bytes'] / 1024**2:.1f} MiB)")
        except (ValueError, KeyError, OSError):
            print(f"  Invalid metadata: {meta.name}")


def clear():
    # Never follow a user-created symlink to another directory.
    if CACHE.is_symlink() or CACHE.parent.is_symlink():
        raise RuntimeError("Refusing to purge a symlinked cache path.")
    if CACHE.exists():
        shutil.rmtree(CACHE)
    print("Local image archives cleared. Running VMs and exam history are untouched.")


# v0.3: retain the existing Mac image cache unchanged. On Linux, use native
# AMD64 Skopeo archives with the same validation and import contract.
if lab.is_kvm():
    def ensure_images(images, *, populate_only=False):
        import sys
        from . import kvm_cache
        from .kvm import confined
        confined()
        return kvm_cache.ensure_images(sys.modules[__name__], images, populate_only=populate_only)

if __name__ == "__main__":
    # Internal Ansible entry point; the parent cka provision already holds the lock.
    import sys
    if sys.argv[1:] != ["prepare"]:
        raise SystemExit("Use cka cache status|warm|clear")
    prepare()
