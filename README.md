# kernel-src-tree-tools
Welcome to the CIQ kernel-src-tree-tools package. This is a collection of scripts we at CIQ use to interact with our Kernel Source Tree.

These are just scripts we have used internally and have decided to share with the community to encourage other to contribute to our requirements more easily.

## KT (Kernel Tools)
In this repo there is a directory called `kt` which contains a "kernel tools"
python package that should be installed into your python environment.  Its purpose
is to consolidate all of the one off or single purpose scripts to share more
common code and functionality. Please see the KT directions in [kt/KT.md](kt/KT.md) for
setup directions.

## ciq-cherry-pick
This script is used to cherry-pick a commit from a remote repository to the current branch.
It is a wrapper around `git cherry-pick -nsx <sha>` command but sets up the incoming commit with the header information we require.
The script will also prep the commit message in the event of merge conflict so the Engineer can easily resolve the conflict and add in their `upstream-diff` comment into the commit message with everything else in the header already in place

Note: We also indent the lines of the commit

### Example: CVE-2022-3565 for jira VULN-168
This is for cherry-picking a commit for `CVE-2024-1234` that is associated to ticket `jira VULN-1234`
```
$ ciq-cherry-pick --jira "VULN-168" --ciq-tag "cve CVE-2022-3565" --commit 2568a7e0832ee30b0a351016d03062ab4e0e0a3f
```

`--ticket` and `--sha` are kept as deprecated aliases for `--jira` and `--commit` (existing automation, e.g. kernel-tools `cve_remediation_automation.py`, still passes them).

This will produce a comment message like:
https://github.com/ctrliq/kernel-src-tree/commit/8998df1511050f09e5ee1379e4c099cacdde7434
```
mISDN: fix use-after-free bugs in l1oip timer handlers

jira VULN-168
cve CVE-2022-3565
commit-author Duoming Zhou <duoming@zju.edu.cn>
commit 2568a7e0832ee30b0a351016d03062ab4e0e0a3f

The l1oip_cleanup() traverses the l1oip_ilist and calls
release_card() to cleanup module and stack. However,
release_card() calls del_timer() to delete the timers
such as keep_tl and timeout_tl. If the timer handler is
running, the del_timer() will not stop it and result in
UAF bugs. One of the processes is shown below:

    (cleanup routine)          |        (timer handler)
release_card()                 | l1oip_timeout()
 ...                           |
 del_timer()                   | ...
 ...                           |
 kfree(hc) //FREE              |
                               | hc->timeout_on = 0 //USE

Fix by calling del_timer_sync() in release_card(), which
makes sure the timer handlers have finished before the
resources, such as l1oip and so on, have been deallocated.

What's more, the hc->workq and hc->socket_thread can kick
those timers right back in. We add a bool flag to show
if card is released. Then, check this flag in hc->workq
and hc->socket_thread.

Fixes: 3712b42d4b1b ("Add layer1 over IP support")
        Signed-off-by: Duoming Zhou <duoming@zju.edu.cn>
        Reviewed-by: Leon Romanovsky <leonro@nvidia.com>
        Signed-off-by: David S. Miller <davem@davemloft.net>
(cherry picked from commit 2568a7e0832ee30b0a351016d03062ab4e0e0a3f)
        Signed-off-by: Greg Rose <g.v.rose@ciq.com>
```

### Alternate commit sources
When the commit to pick is not in mainline yet (e.g. it comes from a subsystem tree, CentOS stream or a stable branch), pass the source instead of `--commit`:
```
$ ciq-cherry-pick --jira "VULN-1234" --ciq-tag "cve CVE-2026-1234" \
    --commit-source centos-stream-9 --commit-source-sha 5db6ef9847717329f12c5ea8aba7e9f588a980c0
```
The source is fetched from the remotes configured in `kt/data/upstream_sources.yaml` (a branch name such as `linux-6.12.y` is resolved against linux-stable).  The picked commit records the provenance with the `commit-source`, `commit-source-sha` and (optional) `commit-source-author` header tags; `commit` still names the mainline counterpart when one is known, or `-` otherwise.

### Fixes: follow-ups
By default the script also cherry-picks mainline commits whose `Fixes:` tag references the picked commit, tagging them `cve-bf`.  Use `--no-pick-fixes` to pick only the requested commit.

## kernel_build.sh and kernel_recompile_kabi.sh
These are two scripts we use to compile, kabi test, and install the kernel to a VM of associated Major and Minor Release.

### Assumed Structure of kernel workspace directory
Currently we all internally work with the same common craoss HOST:VM mounted directory's containing a git repo design like the following:
```
<workdir>
  |- kernel-src-tree
  |- kernel-src-tree-tools
  |- kernel-dist-git
```
The Dist git can be found here: https://github.com/ciq-rocky-lts/kernel

You can find additional information on the kernel-src-tree wiki page:
https://github.com/ctrliq/kernel-src-tree/wiki

### kernel_build.sh
This is the full script that end with the engineer ready to reboot the VM into the new kernel.

### kernel_recompile_kabi.sh
Will only recompile the kernel and check the KABI.

### kernel_remove.sh
This script is intended to clean up "development" kernels. By
"development" kernels, the author means such a kernel that was built
locally for testing if patch(es) for a CVE or customer request apply
correctly and test them. Mainly, it means kernels installed using
`make`, instead of as an RPM package.

The script accepts **only one** `kernel release` (`uname -r`) to
remove. Like so:
```bash
$ ./kernel_remove.sh 4.18.0-ciqlts8_6-83208b00c+
+ requested_kernel_to_remove=4.18.0-ciqlts8_6-83208b00c+
++ rpm -q kernel-core --qf '%{VERSION}-%{RELEASE}\n'
++ sort --version-sort
++ tail -1
+ latest_rpm_kernel=4.18.0-372.32.1.el8_6.86ciq_lts.12.1
++ uname -r
+ current_kernel=4.18.0-372.32.1.el8_6.86ciq_lts.12.1.x86_64
+ '[' -z 4.18.0-ciqlts8_6-83208b00c+ ']'
+ '[' 4.18.0-ciqlts8_6-83208b00c+ == 4.18.0-372.32.1.el8_6.86ciq_lts.12.1 ']'
++ uname -m
+ '[' 4.18.0-ciqlts8_6-83208b00c+ == 4.18.0-372.32.1.el8_6.86ciq_lts.12.1.x86_64 ']'
+ '[' 4.18.0-ciqlts8_6-83208b00c+ == 4.18.0-372.32.1.el8_6.86ciq_lts.12.1.x86_64 ']'
+ '[' -d /lib/modules/4.18.0-ciqlts8_6-83208b00c+ ']'
+ sudo rm -fr /lib/modules/4.18.0-ciqlts8_6-83208b00c+
+ '[' -d /boot/dtb-4.18.0-ciqlts8_6-83208b00c+ ']'
+ '[' -f /boot/config-4.18.0-ciqlts8_6-83208b00c+ ']'
+ '[' -f /boot/initramfs-4.18.0-ciqlts8_6-83208b00c+.img ']'
+ sudo rm -f /boot/initramfs-4.18.0-ciqlts8_6-83208b00c+.img
+ '[' -f /boot/symvers-4.18.0-ciqlts8_6-83208b00c+.xz ']'
+ '[' -f /boot/symvers-4.18.0-ciqlts8_6-83208b00c+.gz ']'
+ '[' -f /boot/System.map-4.18.0-ciqlts8_6-83208b00c+ ']'
+ sudo rm -f /boot/System.map-4.18.0-ciqlts8_6-83208b00c+
+ '[' -f /boot/vmlinuz-4.18.0-ciqlts8_6-83208b00c+ ']'
+ sudo rm -f /boot/vmlinuz-4.18.0-ciqlts8_6-83208b00c+
+ sudo grubby --remove-kernel=/boot/vmlinuz-4.18.0-ciqlts8_6-83208b00c+
```
