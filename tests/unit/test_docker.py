from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from loop_sandbox.runtime import docker as provider


def test_cleanup_disconnects_controller_before_network_remove():
    events = []

    class Network:
        def disconnect(self, name, force):
            events.append("disconnect")

        def remove(self):
            events.append("remove-network")

    class Container:
        def remove(self, force):
            events.append("remove-container")

    class Access:
        def __init__(self, value):
            self.value = value

        def get(self, name):
            return self.value

    class Client:
        networks = Access(Network())
        containers = Access(Container())

        def close(self):
            pass

    with patch.object(provider, "daemon", return_value=Client()):
        provider.cleanup({"container": "worker", "network": "private"})
    assert events == ["remove-container", "disconnect", "remove-network"]


def test_sweep_retains_persistent_computers_and_networks():
    events = []

    class Container:
        def __init__(self, persistent):
            self.labels = {"loop-sandbox.persistent": "true"} if persistent else {}

        def remove(self, force):
            events.append("container")

    class Network:
        def __init__(self, persistent):
            self.attrs = {"Labels": {"loop-sandbox.persistent": "true"} if persistent else {}}

        def disconnect(self, name, force):
            events.append("disconnect")

        def remove(self):
            events.append("network")

    class Collection:
        def __init__(self, values):
            self.values = values

        def list(self, **kwargs):
            return self.values

    class Client:
        containers = Collection([Container(False), Container(True)])
        networks = Collection([Network(False), Network(True)])

        def close(self):
            pass

    with patch.object(provider, "daemon", return_value=Client()):
        provider.sweep()
    assert events == ["container", "disconnect", "network"]


@pytest.mark.parametrize("retain_volumes", [False, True])
def test_failed_provision_only_removes_initial_volumes(retain_volumes):
    client = Mock()
    client.volumes.create.side_effect = lambda *, name, labels: SimpleNamespace(name=name)
    client.containers.run.side_effect = RuntimeError("Synthetic container failure")

    with (
        patch.object(provider, "daemon", return_value=client),
        pytest.raises(RuntimeError, match="Synthetic container failure"),
    ):
        provider.provision("test", "synthetic", persistent=True, retain_volumes=retain_volumes)

    client.networks.create.return_value.remove.assert_called_once()
    expected = [] if retain_volumes else ["loop-sandbox-test-workspace", "loop-sandbox-test-home"]
    assert [call.args[0] for call in client.volumes.get.call_args_list] == expected


def test_delete_files_without_container_record():
    client = Mock()
    with patch.object(provider, "daemon", return_value=client):
        provider.delete_computer({}, "test", True)
    client.containers.get.assert_not_called()
    assert [call.args[0] for call in client.volumes.get.call_args_list] == [
        "loop-sandbox-test-workspace",
        "loop-sandbox-test-home",
    ]
    assert client.volumes.get.return_value.remove.call_count == 2
