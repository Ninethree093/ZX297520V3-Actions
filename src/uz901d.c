/* uz901d - 极简 JSON HTTP API，为 UZ901 Web 工具页提供后端（端口 8080）
 * 只调用 /usr/bin/uz901（execv 参数数组，无 shell 拼接），参数白名单校验。
 * 认证：/etc_rw/uz901/api.pw 中的 md5(密码) 十六进制，请求头 X-UZ901-Auth 或 ?t= 携带。
 */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <signal.h>
#include <poll.h>
#include <time.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <sys/time.h>
#include <netinet/in.h>
#include <arpa/inet.h>

#define PORT 8080
#define PW_FILE "/etc_rw/uz901/api.pw"
#define UZ901 "/usr/bin/uz901"

/* ---------------- MD5 ---------------- */
typedef unsigned int u32;
typedef unsigned char u8;
static const u32 md5_k[64] = {
    0xd76aa478u,0xe8c7b756u,0x242070dbu,0xc1bdceeeu,0xf57c0fafu,0x4787c62au,0xa8304613u,0xfd469501u,
    0x698098d8u,0x8b44f7afu,0xffff5bb1u,0x895cd7beu,0x6b901122u,0xfd987193u,0xa679438eu,0x49b40821u,
    0xf61e2562u,0xc040b340u,0x265e5a51u,0xe9b6c7aau,0xd62f105du,0x02441453u,0xd8a1e681u,0xe7d3fbc8u,
    0x21e1cde6u,0xc33707d6u,0xf4d50d87u,0x455a14edu,0xa9e3e905u,0xfcefa3f8u,0x676f02d9u,0x8d2a4c8au,
    0xfffa3942u,0x8771f681u,0x6d9d6122u,0xfde5380cu,0xa4beea44u,0x4bdecfa9u,0xf6bb4b60u,0xbebfbc70u,
    0x289b7ec6u,0xeaa127fau,0xd4ef3085u,0x04881d05u,0xd9d4d039u,0xe6db99e5u,0x1fa27cf8u,0xc4ac5665u,
    0xf4292244u,0x432aff97u,0xab9423a7u,0xfc93a039u,0x655b59c3u,0x8f0ccc92u,0xffeff47du,0x85845dd1u,
    0x6fa87e4fu,0xfe2ce6e0u,0xa3014314u,0x4e0811a1u,0xf7537e82u,0xbd3af235u,0x2ad7d2bbu,0xeb86d391u
};
static const u8 md5_s[64] = {
    7,12,17,22,7,12,17,22,7,12,17,22,7,12,17,22,
    5,9,14,20,5,9,14,20,5,9,14,20,5,9,14,20,
    4,11,16,23,4,11,16,23,4,11,16,23,4,11,16,23,
    6,10,15,21,6,10,15,21,6,10,15,21,6,10,15,21
};

static void md5_hex(const unsigned char *msg, int len, char *out) {
    u32 a0 = 0x67452301u, b0 = 0xefcdab89u, c0 = 0x98badcfeu, d0 = 0x10325476u;
    int nl = ((len + 8) / 64 + 1) * 64;
    unsigned char *buf = (unsigned char *)calloc(nl, 1);
    if (!buf) { strcpy(out, "00000000000000000000000000000000"); return; }
    memcpy(buf, msg, len);
    buf[len] = 0x80;
    unsigned long long bits = (unsigned long long)len * 8;
    for (int i = 0; i < 8; i++) buf[nl - 8 + i] = (unsigned char)(bits >> (8 * i));
    for (int off = 0; off < nl; off += 64) {
        u32 M[16];
        for (int i = 0; i < 16; i++)
            M[i] = (u32)buf[off + i * 4] | ((u32)buf[off + i * 4 + 1] << 8) |
                   ((u32)buf[off + i * 4 + 2] << 16) | ((u32)buf[off + i * 4 + 3] << 24);
        u32 A = a0, B = b0, C = c0, D = d0;
        for (int i = 0; i < 64; i++) {
            u32 F, g;
            if (i < 16) { F = (B & C) | (~B & D); g = i; }
            else if (i < 32) { F = (D & B) | (~D & C); g = (5 * i + 1) % 16; }
            else if (i < 48) { F = B ^ C ^ D; g = (3 * i + 5) % 16; }
            else { F = C ^ (B | ~D); g = (7 * i) % 16; }
            u32 tmp = D; D = C; C = B;
            u32 x = A + F + md5_k[i] + M[g];
            B = B + ((x << md5_s[i]) | (x >> (32 - md5_s[i])));
            A = tmp;
        }
        a0 += A; b0 += B; c0 += C; d0 += D;
    }
    free(buf);
    unsigned int h[4] = { a0, b0, c0, d0 };
    for (int i = 0; i < 4; i++)
        sprintf(out + i * 8, "%02x%02x%02x%02x", h[i] & 0xff, (h[i] >> 8) & 0xff, (h[i] >> 16) & 0xff, (h[i] >> 24) & 0xff);
    out[32] = 0;
}

/* ---------------- 工具函数 ---------------- */
static long long now_ms(void) {
    struct timeval tv; gettimeofday(&tv, NULL);
    return (long long)tv.tv_sec * 1000 + tv.tv_usec / 1000;
}

static int hexval(int c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static void url_decode(const char *in, char *out, int outsz) {
    int n = 0;
    for (; *in && n < outsz - 1; in++) {
        if (*in == '%' && in[1] && in[2]) {
            int h = hexval(in[1]), l = hexval(in[2]);
            if (h >= 0 && l >= 0) { out[n++] = (char)(h * 16 + l); in += 2; continue; }
        }
        if (*in == '+') { out[n++] = ' '; continue; }
        out[n++] = *in;
    }
    out[n] = 0;
}

static int b64_decode(const char *in, unsigned char *out, int outsz) {
    unsigned int val = 0; int valb = -8, n = 0;
    for (; *in; in++) {
        int c = (unsigned char)*in, d;
        if (c == '=') break;
        if (c >= 'A' && c <= 'Z') d = c - 'A';
        else if (c >= 'a' && c <= 'z') d = c - 'a' + 26;
        else if (c >= '0' && c <= '9') d = c - '0' + 52;
        else if (c == '+') d = 62;
        else if (c == '/') d = 63;
        else continue;
        val = (val << 6) | (unsigned int)d; valb += 6;
        if (valb >= 0) { if (n < outsz - 1) out[n++] = (unsigned char)((val >> valb) & 0xFF); valb -= 8; }
    }
    if (n < outsz) out[n] = 0;
    return n;
}

/* 从表单 body 中取 key 的值（已 URL 解码） */
static int form_get(const char *body, const char *key, char *out, int outsz) {
    int kl = (int)strlen(key);
    const char *p = body;
    while (p && *p) {
        if (!strncmp(p, key, kl) && p[kl] == '=') {
            const char *v = p + kl + 1;
            const char *e = strchr(v, '&');
            int vl = e ? (int)(e - v) : (int)strlen(v);
            char tmp[1024];
            if (vl > (int)sizeof(tmp) - 1) vl = (int)sizeof(tmp) - 1;
            memcpy(tmp, v, vl); tmp[vl] = 0;
            url_decode(tmp, out, outsz);
            return 1;
        }
        p = strchr(p, '&'); if (p) p++;
    }
    out[0] = 0; return 0;
}

static int json_esc(char *dst, int dsz, const char *src) {
    int n = 0;
    for (; src && *src && n < dsz - 7; src++) {
        unsigned char c = (unsigned char)*src;
        if (c == '"' || c == '\\') { dst[n++] = '\\'; dst[n++] = (char)c; }
        else if (c == '\n') { dst[n++] = '\\'; dst[n++] = 'n'; }
        else if (c == '\r') { dst[n++] = '\\'; dst[n++] = 'r'; }
        else if (c == '\t') { dst[n++] = '\\'; dst[n++] = 't'; }
        else if (c < 0x20) { n += sprintf(dst + n, "\\u%04x", c); }
        else dst[n++] = (char)c;
    }
    dst[n] = 0; return n;
}

static int read_pw(char *out, int outsz) {
    FILE *f = fopen(PW_FILE, "r");
    if (!f) return 0;
    if (!fgets(out, outsz, f)) { fclose(f); return 0; }
    fclose(f);
    int n = (int)strlen(out);
    while (n > 0 && (out[n-1] == '\n' || out[n-1] == '\r' || out[n-1] == ' ' || out[n-1] == '\t')) out[--n] = 0;
    return n == 32;
}

/* ---------------- 执行 uz901 ---------------- */
static int run_argv(char *const argv[], char *out, int outsz, int timeout_ms) {
    int pfd[2];
    out[0] = 0;
    if (pipe(pfd)) return -1;
    pid_t pid = fork();
    if (pid < 0) { close(pfd[0]); close(pfd[1]); return -1; }
    if (pid == 0) {
        close(pfd[0]);
        dup2(pfd[1], 1); dup2(pfd[1], 2);
        close(pfd[1]);
        int dn = open("/dev/null", O_RDONLY);
        if (dn >= 0) { dup2(dn, 0); close(dn); }
        execv(argv[0], argv);
        _exit(127);
    }
    close(pfd[1]);
    int total = 0, timedout = 0;
    long long deadline = now_ms() + timeout_ms;
    for (;;) {
        int left = (int)(deadline - now_ms());
        if (left <= 0) { timedout = 1; kill(pid, SIGKILL); break; }
        struct pollfd p = { pfd[0], POLLIN, 0 };
        int pr = poll(&p, 1, left > 200 ? 200 : left);
        if (pr > 0) {
            char buf[1024];
            int n = read(pfd[0], buf, sizeof buf);
            if (n == 0) break;
            if (n < 0) { if (errno == EINTR) continue; break; }
            if (total < outsz - 1) {
                int c = n; if (c > outsz - 1 - total) c = outsz - 1 - total;
                memcpy(out + total, buf, c); total += c;
            }
        }
    }
    out[total] = 0;
    close(pfd[0]);
    int status = 0, rc = 0;
    for (int i = 0; i < 50; i++) {
        pid_t w = waitpid(pid, &status, WNOHANG);
        if (w == pid) break;
        if (w < 0) { status = 0; break; }
        usleep(20000);
    }
    if (timedout) rc = 124;
    else if (WIFEXITED(status)) rc = WEXITSTATUS(status);
    else if (WIFSIGNALED(status)) rc = 128 + WTERMSIG(status);
    /* 去掉尾部空白 */
    while (total > 0 && (out[total-1] == '\n' || out[total-1] == '\r' || out[total-1] == ' ' || out[total-1] == '\t')) out[--total] = 0;
    return rc;
}

/* ---------------- HTTP ---------------- */
static void send_all(int fd, const char *s, int n) {
    while (n > 0) {
        ssize_t w = write(fd, s, n);
        if (w <= 0) { if (w < 0 && errno == EINTR) continue; break; }
        s += w; n -= (int)w;
    }
}

static void send_resp(int cfd, int code, const char *origin, const char *ctype, const char *body, int blen) {
    const char *st = code == 200 ? "OK" : (code == 204 ? "No Content" : (code == 400 ? "Bad Request" : (code == 401 ? "Unauthorized" : "Not Found")));
    char h[768];
    int hl = snprintf(h, sizeof h,
        "HTTP/1.0 %d %s\r\n"
        "Content-Type: %s\r\n"
        "Content-Length: %d\r\n"
        "Cache-Control: no-store\r\n"
        "Access-Control-Allow-Origin: %s\r\n"
        "Access-Control-Allow-Headers: X-UZ901-Auth, Content-Type\r\n"
        "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
        "Vary: Origin\r\n"
        "Connection: close\r\n\r\n",
        code, st, ctype, blen, origin[0] ? origin : "*");
    send_all(cfd, h, hl);
    if (blen > 0) send_all(cfd, body, blen);
}

static void send_json(int cfd, const char *origin, const char *json) {
    send_resp(cfd, 200, origin, "application/json; charset=utf-8", json, (int)strlen(json));
}

static void send_result(int cfd, const char *origin, int rc, const char *out) {
    char j[6144];
    int p = snprintf(j, sizeof j, "{\"ok\":%s,\"rc\":%d,\"out\":\"", rc == 0 ? "true" : "false", rc);
    if (p < 0) p = 0;
    if (p < (int)sizeof j - 8) p += json_esc(j + p, (int)sizeof j - p - 4, out);
    snprintf(j + p, sizeof j - p, "\"}");
    send_json(cfd, origin, j);
}

static int is_digits(const char *s, int maxlen) {
    int n = (int)strlen(s);
    if (n == 0 || n > maxlen) return 0;
    for (; *s; s++) if (*s < '0' || *s > '9') return 0;
    return 1;
}

static int is_domain(const char *s) {
    int n = (int)strlen(s);
    if (n == 0 || n > 253) return 0;
    for (; *s; s++) {
        char c = *s;
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '.' || c == '-' || c == '_')) return 0;
    }
    return 1;
}

static int is_led(const char *s) {
    return !strcmp(s, "wifi_led") || !strcmp(s, "modem_g_led") || !strcmp(s, "modem_r_led");
}

static void handle(int cfd) {
    signal(SIGCHLD, SIG_DFL); /* 子进程内恢复默认，保证 run_argv 的 waitpid 能取到退出码 */
    char buf[8192];
    int n = 0;
    struct timeval tv = { 5, 0 };
    setsockopt(cfd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
    char *he = NULL;
    while (n < (int)sizeof(buf) - 1) {
        int r = read(cfd, buf + n, sizeof(buf) - 1 - n);
        if (r <= 0) break;
        n += r; buf[n] = 0;
        he = strstr(buf, "\r\n\r\n");
        if (!he) he = strstr(buf, "\n\n");
        if (he) break;
    }
    if (n <= 0) return;

    char method[8] = "", target[512] = "";
    if (sscanf(buf, "%7s %511s", method, target) < 2) { send_resp(cfd, 400, "", "application/json", "{\"ok\":false,\"err\":\"bad request\"}", 28); return; }
    char *q = strchr(target, '?');
    if (q) *q++ = 0;
    const char *path = target;

    char origin[160] = "", token[80] = "", ctype[64] = "";
    int clen = 0;
    int hoff = he ? (int)(he - buf) + (he[0] == '\r' ? 4 : 2) : n;
    char *p = strchr(buf, '\n');
    if (p) p++;
    while (p && p < buf + hoff) {
        char *e = strchr(p, '\n');
        if (!e || e > buf + hoff) e = buf + hoff;
        int ll = (int)(e - p);
        while (ll > 0 && (p[ll-1] == '\r' || p[ll-1] == '\n')) ll--;
        if (ll <= 0) break;
        char line[512];
        int c = ll < (int)sizeof(line) - 1 ? ll : (int)sizeof(line) - 1;
        memcpy(line, p, c); line[c] = 0;
        if (!strncasecmp(line, "Origin:", 7)) { char t[160]; url_decode(line + 7, t, sizeof t); snprintf(origin, sizeof origin, "%s", t); while (origin[0] == ' ') memmove(origin, origin + 1, strlen(origin)); }
        else if (!strncasecmp(line, "X-UZ901-Auth:", 13)) { snprintf(token, sizeof token, "%s", line + 13); char *s = token; while (*s == ' ') s++; memmove(token, s, strlen(s) + 1); }
        else if (!strncasecmp(line, "Content-Type:", 13)) { snprintf(ctype, sizeof ctype, "%s", line + 13); }
        else if (!strncasecmp(line, "Content-Length:", 15)) { clen = atoi(line + 15); }
        p = e + 1;
    }
    (void)ctype;

    char body[4096] = "";
    if (clen > 0) {
        int have = n - hoff; if (have < 0) have = 0;
        int take = have < (int)sizeof(body) - 1 ? have : (int)sizeof(body) - 1;
        if (take > 0) memcpy(body, buf + hoff, take);
        int got = take;
        if (clen < (int)sizeof(body) - 1 && got < clen) {
            int r = read(cfd, body + got, clen - got);
            if (r > 0) got += r;
        }
        body[got] = 0;
    }

    /* CORS 预检 */
    if (!strcmp(method, "OPTIONS")) {
        send_resp(cfd, 204, origin, "text/plain", "", 0);
        return;
    }

    /* 登录：校验密码，返回 token=md5(密码) */
    if (!strcmp(path, "/api/login")) {
        char pwenc[256] = "", raw[256];
        unsigned char dec[200];
        char hex[33];
        if (strcmp(method, "POST") || !form_get(body, "password", pwenc, sizeof pwenc)) {
            send_json(cfd, origin, "{\"ok\":false,\"err\":\"bad request\"}");
            return;
        }
        int dl = b64_decode(pwenc, dec, sizeof dec);
        md5_hex(dec, dl, hex);
        char stored[64] = "";
        if (!read_pw(stored, sizeof stored)) {
            send_json(cfd, origin, "{\"ok\":false,\"err\":\"no api password\"}");
            return;
        }
        if (!strcasecmp(hex, stored)) {
            char j[128]; snprintf(j, sizeof j, "{\"ok\":true,\"token\":\"%s\"}", stored);
            send_json(cfd, origin, j);
        } else {
            send_json(cfd, origin, "{\"ok\":false,\"err\":\"bad password\"}");
        }
        (void)raw;
        return;
    }

    /* 认证 */
    char stored[64] = "";
    if (!token[0] && q) {
        /* 支持 ?t=<token> */
        char qq[512]; snprintf(qq, sizeof qq, "%s", q);
        char *tp = strstr(qq, "t=");
        if (tp) { char *amp = strchr(tp, '&'); if (amp) *amp = 0; snprintf(token, sizeof token, "%s", tp + 2); }
    }
    if (!read_pw(stored, sizeof stored) || !token[0] || strcasecmp(token, stored)) {
        send_json(cfd, origin, "{\"ok\":false,\"err\":\"auth\"}");
        return;
    }

    /* 修改工具页口令（需已认证）：password=b64(新密码) */
    if (!strcmp(path, "/api/webpass") && !strcmp(method, "POST")) {
        char pwenc[256] = "";
        unsigned char dec[200];
        char hex[33];
        if (!form_get(body, "password", pwenc, sizeof pwenc)) {
            send_json(cfd, origin, "{\"ok\":false,\"err\":\"bad request\"}");
            return;
        }
        int dl = b64_decode(pwenc, dec, sizeof dec);
        int ok = (dl >= 4 && dl <= 32);
        for (int i = 0; i < dl && ok; i++) if (dec[i] < 0x20 || dec[i] > 0x7e) ok = 0;
        if (!ok) { send_json(cfd, origin, "{\"ok\":false,\"err\":\"password must be 4-32 printable chars\"}"); return; }
        md5_hex(dec, dl, hex);
        char out[512];
        int rc = run_argv((char *const[]){ UZ901, "webpass", (char *)dec, NULL }, out, sizeof out, 5000);
        if (rc == 0) {
            char j[256]; snprintf(j, sizeof j, "{\"ok\":true,\"token\":\"%s\",\"out\":\"Web 工具口令已更新\"}", hex);
            send_json(cfd, origin, j);
        } else {
            send_result(cfd, origin, rc, out);
        }
        return;
    }

    /* 状态 */
    if (!strcmp(path, "/api/state") && !strcmp(method, "GET")) {
        char out[4096];
        int rc = run_argv((char *const[]){ UZ901, "state", NULL }, out, sizeof out, 5000);
        if (out[0] != '{') {
            char j[512]; char esc[300]; json_esc(esc, sizeof esc, out);
            snprintf(j, sizeof j, "{\"ok\":false,\"rc\":%d,\"out\":\"%s\"}", rc, esc);
            send_json(cfd, origin, j);
        } else {
            send_json(cfd, origin, out);
        }
        return;
    }

    /* 动作 */
    if (!strcmp(method, "POST")) {
        char out[2048];
        int rc = -1;
        if (!strcmp(path, "/api/perf")) {
            char mode[32] = "", speed[16] = "";
            form_get(body, "mode", mode, sizeof mode);
            form_get(body, "speed", speed, sizeof speed);
            if (!strcmp(mode, "userspace")) {
                if (!strcmp(speed, "312") || !strcmp(speed, "624"))
                    rc = run_argv((char *const[]){ UZ901, "perf", "userspace", speed, NULL }, out, sizeof out, 6000);
                else { strcpy(out, "invalid speed"); rc = 1; }
            } else if (!strcmp(mode, "powersave") || !strcmp(mode, "balanced") || !strcmp(mode, "performance") ||
                       !strcmp(mode, "interactive") || !strcmp(mode, "conservative")) {
                rc = run_argv((char *const[]){ UZ901, "perf", mode, NULL }, out, sizeof out, 6000);
            } else { strcpy(out, "invalid mode"); rc = 1; }
            send_result(cfd, origin, rc, out); return;
        }
        if (!strcmp(path, "/api/led")) {
            char act[16] = "", led[32] = "", val[8] = "";
            form_get(body, "action", act, sizeof act);
            form_get(body, "led", led, sizeof led);
            form_get(body, "value", val, sizeof val);
            if (!strcmp(act, "on") || !strcmp(act, "off"))
                rc = run_argv((char *const[]){ UZ901, "led", act, NULL }, out, sizeof out, 5000);
            else if (!strcmp(act, "set") && is_led(led) && (!strcmp(val, "0") || !strcmp(val, "1")))
                rc = run_argv((char *const[]){ UZ901, "led", "set", led, val, NULL }, out, sizeof out, 5000);
            else { strcpy(out, "invalid led request"); rc = 1; }
            send_result(cfd, origin, rc, out); return;
        }
        if (!strcmp(path, "/api/qos")) {
            char act[16] = "", down[16] = "", up[16] = "";
            form_get(body, "action", act, sizeof act);
            form_get(body, "down", down, sizeof down);
            form_get(body, "up", up, sizeof up);
            if (!strcmp(act, "clear")) {
                rc = run_argv((char *const[]){ UZ901, "qos", "clear", NULL }, out, sizeof out, 10000);
            } else if (!strcmp(act, "set") && is_digits(down, 7) && is_digits(up, 7)) {
                rc = run_argv((char *const[]){ UZ901, "qos", "set", down, up, NULL }, out, sizeof out, 15000);
            } else { strcpy(out, "invalid qos request"); rc = 1; }
            send_result(cfd, origin, rc, out); return;
        }
        if (!strcmp(path, "/api/dns")) {
            char act[24] = "", servers[128] = "", domain[256] = "";
            form_get(body, "action", act, sizeof act);
            form_get(body, "servers", servers, sizeof servers);
            form_get(body, "domain", domain, sizeof domain);
            if (!strcmp(act, "on") || !strcmp(act, "off") || !strcmp(act, "reload")) {
                rc = run_argv((char *const[]){ UZ901, "dns", act, NULL }, out, sizeof out, 20000);
            } else if (!strcmp(act, "upstream_auto")) {
                rc = run_argv((char *const[]){ UZ901, "dns", "upstream", "auto", NULL }, out, sizeof out, 20000);
            } else if (!strcmp(act, "upstream_set")) {
                char *argv[8]; int ai = 0;
                argv[ai++] = UZ901; argv[ai++] = "dns"; argv[ai++] = "upstream";
                int ok = 1, cnt = 0;
                char tmp[128]; snprintf(tmp, sizeof tmp, "%s", servers);
                char *save = NULL;
                for (char *tok = strtok_r(tmp, ", ", &save); tok; tok = strtok_r(NULL, ", ", &save)) {
                    struct in_addr ia;
                    if (++cnt > 4 || inet_pton(AF_INET, tok, &ia) != 1) { ok = 0; break; }
                    argv[ai++] = strdup(tok);
                }
                if (ok && cnt > 0) {
                    argv[ai] = NULL;
                    rc = run_argv(argv, out, sizeof out, 20000);
                } else { strcpy(out, "invalid servers (1-4 IPv4)"); rc = 1; }
                for (int i = 3; i < ai; i++) free(argv[i]);
            } else if ((!strcmp(act, "block") || !strcmp(act, "unblock")) && is_domain(domain)) {
                rc = run_argv((char *const[]){ UZ901, "dns", act, domain, NULL }, out, sizeof out, 20000);
            } else { strcpy(out, "invalid dns request"); rc = 1; }
            send_result(cfd, origin, rc, out); return;
        }
        if (!strcmp(path, "/api/swap")) {
            char act[16] = "";
            form_get(body, "action", act, sizeof act);
            if (!strcmp(act, "on") || !strcmp(act, "off"))
                rc = run_argv((char *const[]){ UZ901, "swap", act, NULL }, out, sizeof out, 10000);
            else { strcpy(out, "invalid swap request"); rc = 1; }
            send_result(cfd, origin, rc, out); return;
        }
    }

    send_json(cfd, origin, "{\"ok\":false,\"err\":\"not found\"}");
}

int main(void) {
    signal(SIGPIPE, SIG_IGN);
    signal(SIGCHLD, SIG_IGN);
    int s = socket(AF_INET, SOCK_STREAM, 0);
    if (s < 0) return 1;
    int one = 1;
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one);
    struct sockaddr_in a;
    memset(&a, 0, sizeof a);
    a.sin_family = AF_INET;
    a.sin_port = htons(PORT);
    a.sin_addr.s_addr = htonl(INADDR_ANY);
    if (bind(s, (struct sockaddr *)&a, sizeof a) < 0) { close(s); return 1; }
    if (listen(s, 16) < 0) { close(s); return 1; }
    for (;;) {
        int c = accept(s, NULL, NULL);
        if (c < 0) { if (errno == EINTR) continue; usleep(100000); continue; }
        pid_t pid = fork();
        if (pid == 0) { close(s); handle(c); close(c); _exit(0); }
        close(c);
    }
}
