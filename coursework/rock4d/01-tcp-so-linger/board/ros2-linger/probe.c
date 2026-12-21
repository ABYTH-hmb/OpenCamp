/* Local TCP SO_LINGER check. Test the same C file on Linux and StarryOS.
 * No Python, disk access, external network or root privileges required.
 * AArch64 uses the Linux syscall ABI directly to keep the serial transfer small.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <netinet/in.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#if defined(__aarch64__)
long raw(long n, ...);
__asm__(".text\n.global raw\nraw:\n"
        "mov x8,x0\nmov x0,x1\nmov x1,x2\nmov x2,x3\n"
        "mov x3,x4\nmov x4,x5\nmov x5,x6\nsvc 0\nret\n");
#define main _start
#else
#define raw(...) ({ long r_ = syscall(__VA_ARGS__); r_ == -1 ? -(long)errno : r_; })
#endif

static void out(const char *s) {
    long n = 0;
    while (s[n]) n++;
    raw(SYS_write, 1, s, n);
}

static void num(int n) {
    char b[16], *p = b + sizeof b;
    *--p = 0;
    unsigned x = n < 0 ? 0u - (unsigned)n : (unsigned)n;
    do { *--p = '0' + x % 10; } while ((x /= 10));
    if (n < 0) *--p = '-';
    out(p);
}

static void fail(const char *what, int result) {
    out("FAIL "); out(what); out(" result="); num(result);
    if (result < 0) { out(" errno="); num(-result); }
    out("\n");
    raw(SYS_exit, 1);
    __builtin_unreachable();
}

static int check(const char *what, int r) {
    if (r < 0) fail(what, r);
    return r;
}

static int tcp(void) {
    return check("socket", raw(SYS_socket, AF_INET, SOCK_STREAM, 0));
}

static void linger(int fd, int enabled, int seconds) {
    struct linger v = {enabled, seconds}, got = {-1, -1};
    socklen_t len = sizeof got;
    check("setsockopt SO_LINGER", raw(SYS_setsockopt, fd, SOL_SOCKET,
                                       SO_LINGER, &v, sizeof v));
    check("getsockopt SO_LINGER", raw(SYS_getsockopt, fd, SOL_SOCKET,
                                       SO_LINGER, &got, &len));
    out("readback=("); num(got.l_onoff); out(","); num(got.l_linger); out(")\n");
    if (len != sizeof got || got.l_onoff != enabled || got.l_linger != seconds)
        fail("readback", len);
}

static void ready(int fd) {
    struct pollfd p = {.fd = fd, .events = POLLIN};
    struct timespec t = {5, 0};
    int r = raw(SYS_ppoll, &p, 1, &t, 0, 0);
    if (r != 1) fail("ppoll", r);
}

static int send_byte(int fd, char value) {
    return raw(SYS_sendto, fd, &value, 1, MSG_NOSIGNAL, 0, 0);
}

static int receive(int fd, char *p) {
    ready(fd);
    return raw(SYS_recvfrom, fd, p, 1, MSG_DONTWAIT, 0, 0);
}

static void transfer(int a, int b, char value) {
    char ch = 0;
    int r = send_byte(a, value);
    if (r != 1) fail("send", r);
    r = receive(b, &ch);
    if (r != 1 || ch != value) fail("recv", r);
}

static void trial(int enabled) {
    struct sockaddr_in addr = {.sin_family = AF_INET};
    unsigned char *ip = (unsigned char *)&addr.sin_addr;
    ip[0] = 127;
    ip[3] = 1;
    socklen_t len = sizeof addr;
    int l = tcp(), p = tcp();
    check("bind", raw(SYS_bind, l, &addr, len));
    check("listen", raw(SYS_listen, l, 1));
    check("getsockname", raw(SYS_getsockname, l, &addr, &len));
    check("connect", raw(SYS_connect, p, &addr, len));
    ready(l);
    int c = check("accept", raw(SYS_accept4, l, 0, 0, 0));
    transfer(p, c, 'A');
    transfer(c, p, 'B');
    linger(c, enabled, 0);
    check("close", raw(SYS_close, c));
    char ch;
    int r = receive(p, &ch);
    int w = send_byte(p, 'X');
    out("peer_recv="); num(r); out(" peer_send="); num(w); out("\n");
    if (!enabled && (r != 0 || w != 1)) fail("normal close", r ? r : w);
    if (enabled && (r != -ECONNRESET || w != -EPIPE))
        fail("zero linger", r != -ECONNRESET ? r : w);
    raw(SYS_close, p);
    raw(SYS_close, l);
}

int main(void) {
    out("TCP SO_LINGER 127.0.0.1 (negative values = -errno)\n");
    int fd = tcp();
    linger(fd, 1, 3);
    raw(SYS_close, fd);
    trial(0);
    trial(1);
    out("PASS TCP SO_LINGER\n");
    raw(SYS_exit, 0);
    return 0;
}
