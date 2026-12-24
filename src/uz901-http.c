/* uz901-http: 极简 HTTP/1.0 GET 客户端，仅用于访问本机 goahead 接口
 * 用法: uz901-http <path> [host]
 * 输出: 响应体到 stdout；失败返回非 0
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <errno.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <netinet/in.h>
#include <arpa/inet.h>

int main(int argc, char **argv)
{
    if (argc < 2) {
        fprintf(stderr, "usage: uz901-http <path> [host]\n");
        return 2;
    }
    const char *path = argv[1];
    const char *host = (argc >= 3) ? argv[2] : "127.0.0.1";
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0)
        return 3;
    struct timeval tv;
    tv.tv_sec = 4;
    tv.tv_usec = 0;
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof tv);
    struct sockaddr_in sa;
    memset(&sa, 0, sizeof sa);
    sa.sin_family = AF_INET;
    sa.sin_port = htons(80);
    if (inet_pton(AF_INET, host, &sa.sin_addr) != 1) {
        close(fd);
        return 4;
    }
    if (connect(fd, (struct sockaddr *)&sa, sizeof sa) != 0) {
        close(fd);
        return 4;
    }
    char req[1024];
    int n = snprintf(req, sizeof req,
                     "GET %s HTTP/1.0\r\nHost: %s\r\nUser-Agent: uz901\r\nConnection: close\r\n\r\n",
                     path, host);
    if (n <= 0 || n >= (int)sizeof req) {
        close(fd);
        return 5;
    }
    if (write(fd, req, (size_t)n) != n) {
        close(fd);
        return 5;
    }
    char buf[2048];
    int hdr = 1, hlen = 0;
    char tail[4] = {0, 0, 0, 0};
    for (;;) {
        ssize_t r = read(fd, buf, sizeof buf);
        if (r <= 0)
            break;
        if (hdr) {
            for (ssize_t i = 0; i < r; i++) {
                tail[0] = tail[1];
                tail[1] = tail[2];
                tail[2] = tail[3];
                tail[3] = buf[i];
                hlen++;
                /* goahead 不同处理路径换行可能是 \r\n 或 \n，这里三种结尾都识别 */
                int end = (tail[0] == '\r' && tail[1] == '\n' && tail[2] == '\r' && tail[3] == '\n') ||
                          (tail[2] == '\n' && tail[3] == '\n') ||
                          (tail[1] == '\n' && tail[2] == '\r' && tail[3] == '\n');
                if (hlen >= 4 && end) {
                    hdr = 0;
                    if (i + 1 < r)
                        fwrite(buf + i + 1, 1, (size_t)(r - i - 1), stdout);
                    break;
                }
            }
        } else {
            fwrite(buf, 1, (size_t)r, stdout);
        }
    }
    close(fd);
    return hdr ? 6 : 0;
}
