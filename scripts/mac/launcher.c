/* The executable inside the downloadable InfiniteBuild.app.
 * A real Mach-O binary (so the app can be signed with the hardened runtime and notarized by Apple);
 * all it does is run Contents/Resources/launch.sh from its own, signed bundle. */
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(void) {
    char exe[PATH_MAX], real[PATH_MAX], script[PATH_MAX];
    uint32_t size = sizeof exe;
    if (_NSGetExecutablePath(exe, &size) != 0 || realpath(exe, real) == NULL) {
        fprintf(stderr, "InfiniteBuild: can't find its own location\n");
        return 1;
    }
    int n = snprintf(script, sizeof script, "%s/../Resources/launch.sh", dirname(real));
    if (n < 0 || (size_t)n >= sizeof script) return 1;
    execl("/bin/bash", "bash", script, (char *)NULL);
    perror("InfiniteBuild: /bin/bash");
    return 127;
}
