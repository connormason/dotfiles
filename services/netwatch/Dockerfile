FROM python:3.12-slim

# The file capability lets the unprivileged container user open ping's raw socket (compose adds NET_RAW)
RUN apt-get update && apt-get install -y --no-install-recommends iputils-ping libcap2-bin \
    && setcap cap_net_raw+ep /usr/bin/ping && rm -rf /var/lib/apt/lists/*

# A new named volume copies this directory's ownership, so the unprivileged user can write to it
RUN mkdir /data && chown 1000:1000 /data
COPY netwatch.py /app/netwatch.py
CMD ["python", "-u", "/app/netwatch.py"]
