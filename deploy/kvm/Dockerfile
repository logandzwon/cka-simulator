FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    qemu-system-x86 qemu-system-data qemu-utils seabios cloud-image-utils genisoimage \
    iproute2 iptables openssh-client ca-certificates curl skopeo \
    python3 python3-venv git && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/cka
COPY . .
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -e .
ENV PATH="/opt/venv/bin:${PATH}"
