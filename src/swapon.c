/* swapon / swapoff 极简实现
 * 本机 busybox 未编入 swapon applet，而原厂 /etc/rc 会执行 `swapon /dev/zram0`，
 * 因此提供同名小工具放在 /sbin/swapon，让开机 zram 交换分区真正生效。
 * 用法: swapon <device>...        启用交换
 *       swapon -u <device>...     关闭交换（等价 swapoff，供 /sbin/swapoff 脚本调用）
 *       以 swapoff 为 argv[0] 运行时同样按关闭处理
 */
#include <stdio.h>
#include <string.h>
#include <errno.h>
#include <unistd.h>
#include <sys/swap.h>

int main(int argc, char **argv)
{
    const char *base = strrchr(argv[0], '/');
    base = base ? base + 1 : argv[0];
    int off = strcmp(base, "swapoff") == 0;
    int ret = 0, done = 0;
    for (int i = 1; i < argc; i++) {
        if (argv[i][0] == '-' && argv[i][1] != '\0') {
            if (strcmp(argv[i], "-u") == 0 || strcmp(argv[i], "--off") == 0) {
                off = 1;
                continue;
            }
            if (strcmp(argv[i], "-a") == 0)
                continue;
            if (strcmp(argv[i], "-h") == 0 || strcmp(argv[i], "--help") == 0) {
                printf("usage: %s [-u] <device>...\n", base);
                return 0;
            }
            continue;
        }
        int r = off ? swapoff(argv[i]) : swapon(argv[i], 0);
        if (r != 0) {
            fprintf(stderr, "%s: %s: %s\n", base, argv[i], strerror(errno));
            ret = 1;
        } else {
            done++;
        }
    }
    if (!done && ret == 0) {
        fprintf(stderr, "usage: %s [-u] <device>...\n", base);
        return 1;
    }
    return ret;
}
