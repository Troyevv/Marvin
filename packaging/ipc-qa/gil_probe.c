// Disposable CPython benchmark. CDLL drops the calling thread's GIL before
// entering this function. Both timestamps are native, including the first
// one, which must not wait for a Python callback.
#ifdef _WIN32
#include <windows.h>
#define EXPORT __declspec(dllexport)
static double seconds(void) {
    LARGE_INTEGER ticks, rate;
    QueryPerformanceFrequency(&rate);
    QueryPerformanceCounter(&ticks);
    return (double)ticks.QuadPart / rate.QuadPart;
}
static void pause_thread(void) { Sleep(5); }
#else
#include <time.h>
#define EXPORT
static double seconds(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + 1e-9 * t.tv_nsec;
}
static void pause_thread(void) {
    struct timespec delay = {0, 5000000};
    nanosleep(&delay, NULL);
}
#endif

// CPython 3.12 PyGILState_STATE is an int-sized enum. Use the running
// interpreter's two exported functions, not a second linked interpreter.
EXPORT int sample_gil(int (*ensure)(void), void (*release)(int),
                      double *wait_ms, int capacity, double duration) {
    double until = seconds() + duration;
    int count = 0;
    while (count < capacity && seconds() < until) {
        pause_thread();
        double begin = seconds();
        int state = ensure();
        double elapsed = seconds() - begin;
        release(state);
        wait_ms[count++] = elapsed * 1000;
    }
    return count;
}
