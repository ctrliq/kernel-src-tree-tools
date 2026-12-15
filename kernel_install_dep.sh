#!/bin/sh
set -e

# So we can detect what version of Rocky we are running on
. /etc/os-release

# - libnl3-devel, mbedtls-devel (EPEL) are needed for net/ovpn selftests (ovpn-cli)
# - vim-common is needed for xxd which is used by some tests
# - libgcc.i686 and glibc-devel.i686 are needed for 32-bit tests on Rocky 8 and 9
#   (tools were removed in 10)
# - lld is needed because of 3e6fe5ce4d48 ("libbpf: Fix internal USDT address
#   translation logic for shared libraries") which needs the clang linker
# - libasan-static is required for gcc builds

install_kselftest_deps_8() {
    echo
    echo "Installing kselftest deps for Rocky 8"
    echo
    sudo dnf -y groupinstall 'Development Tools'
    sudo dnf -y install epel-release
    # EPEL repos use $releasever which breaks when vault-pinned to a minor version (e.g. 8.6)
    sudo sed -i 's/\$releasever/8/g' /etc/yum.repos.d/epel*.repo
    sudo dnf config-manager --set-enabled powertools
    sudo dnf -y install --enablerepo=devel \
    VirtualGL \
    alsa-lib-devel \
    bc \
    clang \
    conntrack-tools \
    curl \
    dropwatch \
    dwarves \
    e2fsprogs \
    ethtool \
    fuse \
    glibc \
    glibc-devel.i686 \
    iperf3 \
    iptables \
    iputils \
    ipvsadm \
    jq \
    kernel-devel \
    kernel-tools \
    libasan \
    libcap-devel \
    libcap-ng-devel \
    libgcc.i686 \
    libmnl-devel \
    libmount-devel \
    libreswan \
    libubsan \
    llvm \
    ncurses-devel \
    net-tools \
    netsniff-ng \
    nftables \
    nmap-ncat \
    numactl-devel \
    openssl \
    openssl-devel \
    perf \
    popt-devel \
    python3 \
    python3-docutils \
    python3-pip \
    rsync \
    socat \
    tcpdump \
    teamd \
    traceroute \
    wget

    # Not available on all 8.x minor releases
    sudo dnf -y install --skip-broken --enablerepo=devel \
    fuse-devel \
    gcc-toolset-13-libasan-devel \
    glibc-static \
    glibc-static.i686 \
    || echo "Optional packages not available or install failed; continuing."

    pip3 install --user \
    jsonschema \
    netaddr \
    packaging \
    'pyftpdlib<2.2' \
    pyparsing \
    pytest \
    pyyaml \
    scapy \
    tftpy

    sudo dnf -y update
    sudo systemctl restart sshd
}

install_kselftest_deps_9() {
    echo
    echo "Installing kselftest deps for Rocky 9"
    echo
    sudo dnf -y groupinstall 'Development Tools'
    sudo dnf -y install epel-release
    # EPEL repos use $releasever which breaks when vault-pinned to a minor version (e.g. 9.2)
    sudo sed -i 's/\$releasever/9/g' /etc/yum.repos.d/epel*.repo
    sudo dnf -y install --enablerepo=crb,devel \
    alsa-lib-devel \
    bc \
    clang \
    conntrack-tools \
    curl \
    dropwatch \
    dwarves \
    e2fsprogs \
    ethtool \
    fuse \
    fuse-devel \
    glibc \
    glibc-devel.i686 \
    glibc-static \
    glibc-static.i686 \
    iperf3 \
    iptables \
    iputils \
    ipvsadm \
    jq \
    kernel-devel \
    kernel-tools \
    libasan \
    libasan-static \
    libcap-devel \
    libcap-ng-devel \
    libgcc.i686 \
    libmnl-devel \
    libmount-devel \
    libnl3-devel \
    libreswan \
    libubsan \
    lld \
    llvm \
    mbedtls-devel \
    ncurses-devel \
    net-tools \
    netsniff-ng \
    nftables \
    nmap-ncat \
    numactl-devel \
    openssl-devel \
    packetdrill \
    perf \
    popt-devel \
    python3-docutils \
    python3-pip \
    rsync \
    socat \
    tcpdump \
    teamd \
    traceroute \
    wget \
    vim-common

    # Not available on all 9.x minor releases
    sudo dnf -y install --skip-broken --enablerepo=crb,devel \
    VirtualGL \
    liburing-devel \
    virtme-ng \
    || echo "Optional packages not available or install failed; continuing."

    pip3 install --user \
    jsonschema \
    netaddr \
    packaging \
    pyftpdlib \
    pyparsing \
    pytest \
    pyyaml \
    scapy \
    tftpy \
    wheel

    sudo dnf -y update
    sudo systemctl restart sshd
}

install_kselftest_deps_10() {
    echo
    echo "Installing kselftest deps for Rocky 10"
    echo
    sudo dnf -y groupinstall 'Development Tools'
    sudo dnf -y install epel-release
    sudo dnf -y install --enablerepo=crb,devel \
    alsa-lib-devel \
    bc \
    clang \
    conntrack-tools \
    curl \
    dwarves \
    e2fsprogs \
    ethtool \
    fuse \
    fuse-devel \
    fuse3 \
    fuse3-devel \
    glibc \
    glibc-static \
    iperf3 \
    iptables \
    iputils \
    ipvsadm \
    jq \
    kernel-devel \
    kernel-tools \
    libasan \
    libasan-static \
    libcap-devel \
    libcap-ng-devel \
    libmnl-devel \
    libmount-devel \
    libnl3-devel \
    libreswan \
    libubsan \
    liburing-devel \
    lld \
    llvm \
    mbedtls-devel \
    ncurses-devel \
    net-tools \
    netsniff-ng \
    nftables \
    nmap-ncat \
    numactl-devel \
    openssl-devel \
    packetdrill \
    perf \
    popt-devel \
    python3-docutils \
    python3-pip \
    rsync \
    socat \
    tcpdump \
    traceroute \
    virtme-ng \
    wget \
    vim-common


    pip3 install --user \
    jsonschema \
    netaddr \
    packaging \
    pyftpdlib \
    pyparsing \
    pytest \
    pyyaml \
    scapy \
    tftpy \
    wheel

    sudo dnf -y update
    sudo systemctl restart sshd
}

case "${VERSION_ID%%.*}" in
    10)
        install_kselftest_deps_10
        ;;
    9)
        install_kselftest_deps_9
        ;;
    8)
        install_kselftest_deps_8
        ;;
esac
