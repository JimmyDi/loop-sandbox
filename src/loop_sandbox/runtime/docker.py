import os

import docker

PREFIX = "loop-sandbox-"


def daemon():
    return docker.from_env()


def cleanup(rec):
    client = daemon()
    try:
        try:
            client.containers.get(rec["container"]).remove(force=True)
        except docker.errors.NotFound:
            pass
        try:
            network = client.networks.get(rec["network"])
            disconnect(network)
            network.remove()
        except docker.errors.NotFound:
            pass
    finally:
        client.close()


def provision(sid, token, *, persistent=False, desktop=False, retain_volumes=False, time_zone=None):
    client = daemon()
    network = None
    container = None
    volumes = {}
    try:
        labels = {"loop-sandbox.owner": "local"}
        if persistent:
            labels["loop-sandbox.persistent"] = "true"
        network = client.networks.create(
            PREFIX + sid,
            driver="bridge",
            internal=os.getenv("ALLOW_EGRESS", "0") != "1",
            labels=labels,
        )
        controller = client.containers.get(os.getenv("CONTROLLER_CONTAINER", "loop-sandbox-api"))
        network.connect(controller)
        if persistent:
            for mount, suffix in (("/workspace", "workspace"), ("/home/worker", "home")):
                volume = client.volumes.create(name=PREFIX + sid + "-" + suffix, labels=labels)
                volumes[volume.name] = {"bind": mount, "mode": "rw"}
        image = (
            os.getenv("DESKTOP_IMAGE", "loop-sandbox-desktop:local")
            if desktop
            else os.getenv("WORKER_IMAGE", "loop-sandbox-worker:local")
        )
        container = client.containers.run(
            image,
            name=PREFIX + sid,
            detach=True,
            network=network.name,
            environment={
                "WORKER_TOKEN": token,
                **({"TZ": zone} if (zone := time_zone or os.getenv("TZ")) else {}),
                **({"ECHO_WORKER": "1", "HOME": "/home/worker"} if persistent else {}),
            },
            labels=labels,
            mem_limit=os.getenv("DESKTOP_MEM_LIMIT", "4g") if desktop else "1g",
            nano_cpus=2_000_000_000 if desktop else 1_000_000_000,
            pids_limit=512 if desktop else 256,
            read_only=True,
            tmpfs={
                "/tmp": "rw,nosuid,nodev,size=512m" if desktop else "rw,nosuid,nodev,size=256m",
                **({} if persistent else {"/workspace": "rw,nosuid,nodev,size=128m,mode=1777"}),
            },
            volumes=volumes,
            cap_drop=["ALL"],
            security_opt=["no-new-privileges:true"],
            shm_size=os.getenv("DESKTOP_SHM_SIZE", "1g") if desktop else "256m",
            init=True,
        )
        return {
            "container": container.id,
            "network": network.name,
            "url": "http://" + container.name + ":8000",
            "token": token,
            **({"persistent": True, "desktop": desktop} if persistent else {}),
        }
    except Exception:
        try:
            if container:
                container.remove(force=True)
            if network:
                disconnect(network)
                network.remove()
        finally:
            if volumes and not retain_volumes:
                remove_volumes(client, volumes)
        raise
    finally:
        client.close()


def sweep():
    client = daemon()
    try:
        for container in client.containers.list(
            all=True, filters={"label": "loop-sandbox.owner=local"}
        ):
            if container.labels.get("loop-sandbox.persistent") != "true":
                container.remove(force=True)
        for network in client.networks.list(filters={"label": "loop-sandbox.owner=local"}):
            if network.attrs.get("Labels", {}).get("loop-sandbox.persistent") != "true":
                disconnect(network)
                network.remove()
    finally:
        client.close()


def disconnect(network):
    try:
        network.disconnect(os.getenv("CONTROLLER_CONTAINER", "loop-sandbox-api"), force=True)
    except docker.errors.APIError as error:
        if error.status_code != 404 and "is not connected" not in str(error):
            raise


def is_running(rec):
    """Only a confirmed missing/stopped container permits automatic replacement."""
    client = daemon()
    try:
        try:
            return client.containers.get(rec["container"]).status == "running"
        except docker.errors.NotFound:
            return False
    finally:
        client.close()


def computer_state(rec):
    client = daemon()
    try:
        try:
            return client.containers.get(rec["container"]).status
        except docker.errors.NotFound:
            return "missing"
    finally:
        client.close()


def computer_power(rec, start):
    client = daemon()
    try:
        container = client.containers.get(rec["container"])
        if start:
            network = client.networks.get(rec["network"])
            controller = client.containers.get(
                os.getenv("CONTROLLER_CONTAINER", "loop-sandbox-api")
            )
            network.reload()
            if controller.id not in network.attrs.get("Containers", {}):
                network.connect(controller)
            container.start()
        else:
            container.stop(timeout=10)
    finally:
        client.close()


def remove_volumes(client, names):
    for name in names:
        try:
            client.volumes.get(name).remove()
        except docker.errors.NotFound:
            pass


def delete_computer(rec, sid, delete_files):
    if "container" in rec:
        cleanup(rec)
    if delete_files:
        client = daemon()
        try:
            remove_volumes(
                client, (PREFIX + sid + "-" + suffix for suffix in ("workspace", "home"))
            )
        finally:
            client.close()
