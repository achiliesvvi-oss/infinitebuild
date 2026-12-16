#!/usr/bin/env python3
import sys, json, os
log = os.environ.get("FAKE_DOCKER_LOG", "/tmp/fake_docker.log")
open(log, "a").write(json.dumps(sys.argv[1:]) + "\n")
a = sys.argv[1:]
if a[0] == "ps" and "-s" in a:
    print("infinitebuild-000\t312MB (virtual 1.9GB)\trunning")
elif a[0] == "ps":
    print("infinitebuild-000")
elif a[0] == "stats":
    print("infinitebuild-000\t742.3MiB / 1GiB\t3.21%")
elif a[0] == "images":
    print("")
elif a[0] == "image":
    print(str(1600 * 2**20))
elif a[0] == "inspect":
    print("phone")
else:
    print("ok")
