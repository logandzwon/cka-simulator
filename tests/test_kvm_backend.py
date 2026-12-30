import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from cka import lab, kvm, kvm_cache
import yaml

class KVMTests(unittest.TestCase):
    def test_topology(self):
        self.assertEqual(len(lab.MACHINES),5)
        self.assertEqual(sum(kvm.ram(n) for n in lab.MACHINES),16384)
        self.assertEqual(len({kvm.ip(n) for n in lab.MACHINES}),5)
        self.assertEqual(len({kvm.mac(n) for n in lab.MACHINES}),5)
        for n in lab.MACHINES:
            args=kvm.args(n)
            self.assertEqual(args[args.index("-accel")+1],"kvm")
            self.assertEqual(args[args.index("-smp")+1],"2")
            self.assertIn("tap,id=net0,ifname="+kvm.tap(n),",".join(args))
        with self.assertRaises(ValueError): kvm.ip("production")

    def test_cloud_init_and_inventory(self):
        pub="ssh-ed25519 AAAATEST test"
        users,meta,net=kvm.seed_data("a-cp",pub)
        self.assertEqual(yaml.safe_load(users)["users"][0]["ssh_authorized_keys"],[pub])
        self.assertFalse(yaml.safe_load(users)["ssh_pwauth"])
        cfg=yaml.safe_load(net)["ethernets"]["examnet"]
        self.assertEqual(cfg["addresses"],[kvm.ip("a-cp")+"/24"])
        self.assertFalse(cfg["dhcp4"])
        self.assertEqual(cfg["match"]["macaddress"],kvm.mac("a-cp"))
        hosts,inv=kvm.inventory({"guest_arch":"amd64"})
        self.assertEqual(set(hosts),set(lab.MACHINES))
        self.assertEqual(inv["all"]["children"]["workers"]["hosts"]["b-worker"]["control_plane"],"b-cp")

    def test_dispatch_and_guard(self):
        with patch.dict(os.environ,{"CKA_BACKEND":"kvm","CKA_COMPOSE_CONTAINER":"0"}):
            with self.assertRaises(RuntimeError): kvm.confined()
            with patch.object(kvm,"guest") as g:
                lab.guest("terminal","true")
                g.assert_called_once_with("terminal","true")
            with self.assertRaises(RuntimeError): lab.lima("delete","production")
        with patch.dict(os.environ,{"CKA_BACKEND":"lima"}),patch.object(lab,"_lima_guest") as g:
            lab.guest("terminal","true"); g.assert_called_once_with("terminal","true")

    def test_destroy_refuses_live_disk(self):
        with patch.object(kvm,"alive",return_value=True):
            with self.assertRaises(RuntimeError): kvm.clear_disks()

    def test_qcow2_overlay_args(self):
        with tempfile.TemporaryDirectory() as d,patch.object(kvm,"VMS",Path(d)),patch.object(kvm,"run") as run:
            kvm.create_disk("b-worker",Path("/bulk/base.qcow2"),prepared=True)
            args=run.call_args.args
            self.assertEqual(args[:7],("qemu-img","create","-f","qcow2","-F","qcow2","-b"))
            self.assertEqual(args[-1],"25G")
            self.assertNotIn("cloud-localds",args)

    def test_cache_miss_uses_amd64(self):
        with tempfile.TemporaryDirectory() as d:
            c=MagicMock(); c.CACHE=Path(d); c.PLATFORM="linux/amd64"
            c.load_nodes.return_value={n:set() for n in lab.NODES}
            c.canonical.side_effect=lambda x:x
            c.valid_archive.return_value=None
            c.cache_paths.return_value=(Path(d)/"image.tar",Path(d)/"image.json")
            c.sha256.return_value="test"
            def fake_run(args,**kwargs):
                self.assertIn("amd64",args)
                for arg in args:
                    if arg.startswith("docker-archive:"): Path(arg.split(":")[1]).write_bytes(b"fixture")
            with patch.object(lab,"run",side_effect=fake_run):
                kvm_cache.ensure_images(c,{"example/image:1":("a-cp","a-worker")})
            self.assertEqual(c.import_image.call_count,2)
            self.assertTrue((Path(d)/"image.tar").exists())

    def test_compose_isolation(self):
        y=yaml.safe_load((lab.ROOT/"compose.yaml").read_text())
        service=y["services"]["simulator"]
        self.assertNotIn("privileged",service)
        self.assertNotIn("network_mode",service)
        self.assertNotIn("ports",service)
        self.assertEqual(service["devices"],["/dev/kvm:/dev/kvm","/dev/net/tun:/dev/net/tun"])
        self.assertEqual(service["cap_add"],["NET_ADMIN"])
        self.assertTrue(all(v["bind"]["create_host_path"] is False for v in service["volumes"]))
        self.assertNotIn("docker.sock",str(y))

if __name__=="__main__": unittest.main()
