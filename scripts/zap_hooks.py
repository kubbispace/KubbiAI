"""Seed protected, read-only routes in the disposable local ZAP scan."""

import os
import re


def zap_started(zap, target):
    print("Configuring authenticated local scan", flush=True)
    zap.replacer.add_rule(
        description="disposable-fixture-token",
        enabled=True,
        matchtype="REQ_HEADER",
        matchregex=False,
        matchstring="Authorization",
        replacement="Bearer " + os.environ["KUBBI_DAST_TOKEN"],
        url=re.escape(target.rstrip("/")) + r"/.*",
    )
    zap.spider.set_option_process_form(False)
    zap.spider.set_option_post_form(False)
    zap.spider.exclude_from_scan(r".*/kubbi/(login|logout|callback|roles|auth/.*).*")
    for path in os.environ["KUBBI_DAST_PATHS"].split(","):
        print("Seeding " + path, flush=True)
        zap.urlopen(target.rstrip("/") + path, timeout=15, allow_redirects=False)
    return zap, target
