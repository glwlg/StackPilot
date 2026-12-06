"""Debian-specific safety adaptations to the pinned subscription script."""

import re
from pathlib import Path


def patch_subscription(path: Path) -> None:
    text = path.read_text()
    marker = '. /opt/stackpilot-openclash/runtime/share/openclash/uci.sh\n'
    assert text.count(marker) == 1
    text = text.replace(marker, marker + '. /opt/stackpilot-openclash/runtime/share/openclash/debian-subscription-env.sh || exit 1\n')
    text, count = re.subn(r"^([ \t]*)config_download_direct$", r"\1config_error", text, flags=re.MULTILINE)
    assert count == 4
    start = text.index("\nchange_dns()\n")
    end = text.index("\nserver_key_match()", start)
    text = text[:start] + text[end:]
    text = text.replace("Subscribed Failed, Trying to Download Without Agent...", "Subscription Update Failed...")
    text = text.replace("Config File Format Validation Failed, Trying To Download Without Agent...", "Config File Format Validation Failed...")
    text = text.replace("Has No Proxy Field, Trying To Download Without Agent...", "Has No Proxy Field...")
    old = '''         LOG_ERROR "Ruby Works Abnormally, Please Check The Ruby Library Depends!"
         only_download=1
         config_su_check'''
    assert text.count(old) == 1
    text = text.replace(old, '''         LOG_ERROR "Ruby Works Abnormally, Please Check The Ruby Library Depends!"
         config_error''')
    old = '''      test_info=$($CLASH -t -d $CLASH_CONFIG -f "$CFG_FILE" -age-secret-key "$SECRET_KEY")
      local IFS=$'\\n' '''.rstrip()
    new = '''      test_info=$($CLASH -t -d $CLASH_CONFIG -f "$CFG_FILE" -age-secret-key "$SECRET_KEY")
      test_result=$?
      local IFS=$'\\n' '''.rstrip()
    assert text.count(old) == 1
    text = text.replace(old, new)
    old = '''      if [ -n "$(echo "$test_info" |grep "test failed")" ]; then'''
    assert text.count(old) == 1
    text = text.replace(old, '''      if [ "$test_result" -ne 0 ] || [ -n "$(echo "$test_info" |grep "test failed")" ]; then''')
    old = '''   else
      return 0
   fi
}

yaml_sub_validate()'''
    assert text.count(old) == 1
    text = text.replace(old, '''   else
      LOG_ERROR "Mihomo executable is unavailable"
      return 1
   fi
}

yaml_sub_validate()''')
    path.write_text(text)
    patch_restart_result(path)


def patch_restart_result(path: Path) -> None:
    text = path.read_text()
    marker = 'dec_job_counter_and_restart "$restart"\n'
    assert text.count(marker) == 1
    text = text.replace(
        marker,
        '''if ! dec_job_counter_and_restart "$restart"; then
   LOG_ERROR "Config update completed, but applying it failed"
   exit_code=1
fi
''',
    )
    path.write_text(text)


def patch_jobs(path: Path) -> None:
    """Keep the update process alive until the Debian bridge finishes."""
    text = path.read_text()
    old = '''   if [ $cnt -eq 0 ] && [ "$restart" -eq 1 ] && [ "$(unify_ps_prevent)" -eq 0 ]; then
      /etc/init.d/openclash restart >/dev/null 2>&1 &
      rm -rf "$JOB_COUNTER_FILE" >/dev/null 2>&1
   fi

   flock -u 999
}'''
    new = '''   local result=0
   if [ $cnt -eq 0 ] && [ "$restart" -eq 1 ]; then
      /etc/init.d/openclash restart >/dev/null 2>&1 || result=1
      rm -f "$JOB_COUNTER_FILE"
   fi

   flock -u 999
   return "$result"
}'''
    assert text.count(old) == 1
    path.write_text(text.replace(old, new))
