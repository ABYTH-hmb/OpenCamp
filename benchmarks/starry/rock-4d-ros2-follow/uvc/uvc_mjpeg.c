/* Minimal libuvc MJPEG capture for the StarryOS usbfs interface. */
#define _POSIX_C_SOURCE 200809L

#include <errno.h>
#include <inttypes.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include <libuvc/libuvc.h>

#define MAX_FRAME_BYTES (8U * 1024U * 1024U)
#define NS_PER_SEC UINT64_C(1000000000)

static volatile sig_atomic_t stopping;

static void stop_capture(int signum)
{
    (void)signum;
    stopping = 1;
}

static int configure_signals(void)
{
    struct sigaction action = {.sa_handler = stop_capture};
    if (sigemptyset(&action.sa_mask) < 0 ||
        sigaction(SIGINT, &action, NULL) < 0 ||
        sigaction(SIGTERM, &action, NULL) < 0) {
        return -1;
    }
    action.sa_handler = SIG_IGN;
    return sigaction(SIGPIPE, &action, NULL);
}

static int parse(const char *str, int base, int max)
{
    errno = 0;
    char *end = NULL;
    long value = strtol(str, &end, base);
    if (errno || end == str || *end || value < 1 || value > max) {
        return -1;
    }
    return (int)value;
}

static uint64_t clock_ns(clockid_t clock_id)
{
    struct timespec now;
    if (clock_gettime(clock_id, &now) != 0) {
        perror("clock_gettime");
        exit(EXIT_FAILURE);
    }
    return (uint64_t)now.tv_sec * NS_PER_SEC + (uint64_t)now.tv_nsec;
}

static int put_frame(const uvc_frame_t *frame, uint64_t stamp, int one)
{
    if (!one) {
        unsigned char prefix[12];
        uint32_t size = (uint32_t)frame->data_bytes;
        for (size_t i = 0; i < 8; i++) {
            prefix[i] = (unsigned char)(stamp >> ((7 - i) * 8));
        }
        for (size_t i = 0; i < 4; i++) {
            prefix[8 + i] = (unsigned char)(size >> ((3 - i) * 8));
        }
        if (fwrite(prefix, 1, sizeof(prefix), stdout) != sizeof(prefix)) {
            return -1;
        }
    }
    if (fwrite(frame->data, 1, frame->data_bytes, stdout) != frame->data_bytes) {
        return -1;
    }
    return fflush(stdout);
}

int main(int argc, char **argv)
{
    const int one = argc == 7 && strcmp(argv[6], "--one") == 0;
    const int on_demand = argc == 7 && strcmp(argv[6], "--on-demand") == 0;
    if (argc < 6 || argc > 7 || (argc == 7 && !one && !on_demand)) {
        fprintf(stderr, "usage: %s VID_HEX PID_HEX WIDTH HEIGHT FPS [--one|--on-demand]\n",
                argv[0]);
        return EXIT_FAILURE;
    }
    const int vid = parse(argv[1], 16, 65535);
    const int pid = parse(argv[2], 16, 65535);
    const int width = parse(argv[3], 10, 8192);
    const int height = parse(argv[4], 10, 8192);
    const int fps = parse(argv[5], 10, 240);
    if (vid < 0 || pid < 0 || width < 0 || height < 0 || fps < 0) {
        fputs("invalid camera profile\n", stderr);
        return EXIT_FAILURE;
    }

    if (configure_signals() < 0) {
        perror("configure signals");
        return EXIT_FAILURE;
    }

    uint64_t started = clock_ns(CLOCK_MONOTONIC);
    uvc_context_t *context = NULL;
    uvc_device_t *device = NULL;
    uvc_device_handle_t *handle = NULL;
    uvc_stream_handle_t *stream = NULL;
    uvc_stream_ctrl_t profile;
    const char *operation = "uvc_init";
    uvc_error_t error = uvc_init(&context, NULL);
    if (error < 0) {
        goto cleanup;
    }
    operation = "uvc_find_device";
    error = uvc_find_device(context, &device, vid, pid, NULL);
    if (error < 0) {
        goto cleanup;
    }
    operation = "uvc_open";
    error = uvc_open(device, &handle);
    if (error < 0) {
        goto cleanup;
    }
    operation = "uvc_get_stream_ctrl_format_size (MJPEG)";
    error = uvc_get_stream_ctrl_format_size(handle, &profile, UVC_FRAME_FORMAT_MJPEG,
                                            width, height, fps);
    if (error < 0) {
        goto cleanup;
    }
    operation = "uvc_stream_open_ctrl";
    error = uvc_stream_open_ctrl(handle, &stream, &profile);
    if (error < 0) {
        goto cleanup;
    }
    operation = "uvc_stream_start";
    error = uvc_stream_start(stream, NULL, NULL, 0);
    if (error < 0) {
        goto cleanup;
    }

    int first = 1;
    while (!stopping) {
        if (on_demand && getchar() == EOF) {
            if (ferror(stdin) && !stopping) {
                operation = "read frame request";
                error = UVC_ERROR_IO;
            }
            break;
        }

        uvc_frame_t *frame = NULL;
        operation = "uvc_stream_get_frame";
        error = uvc_stream_get_frame(stream, &frame, first ? 2000000 : 800000);
        if (stopping) {
            error = UVC_SUCCESS;
            break;
        }
        if (error < 0) {
            break;
        }
        if (!frame || frame->frame_format != UVC_FRAME_FORMAT_MJPEG ||
            !frame->data || frame->data_bytes < 4 || frame->data_bytes > MAX_FRAME_BYTES) {
            error = UVC_ERROR_IO;
            break;
        }
        uint64_t received = (uint64_t)frame->capture_time_finished.tv_sec * NS_PER_SEC +
                            (uint64_t)frame->capture_time_finished.tv_nsec;
        uint64_t now = clock_ns(CLOCK_MONOTONIC);
        uint64_t wall = clock_ns(CLOCK_REALTIME);
        if (received == 0 || received > now || now - received > wall) {
            operation = "read frame timestamp";
            error = UVC_ERROR_IO;
            break;
        }
        uint64_t stamp = wall - (now - received);
        if (first) {
            fprintf(stderr, "UVC_FIRST_FRAME %04x:%04x %ux%u seq=%u bytes=%zu elapsed_ms=%.3f wall_ns=%" PRIu64 "\n",
                    vid, pid, frame->width, frame->height, frame->sequence,
                    frame->data_bytes, (clock_ns(CLOCK_MONOTONIC) - started) / 1e6, stamp);
            first = 0;
        }
        if (put_frame(frame, stamp, one) != 0) {
            operation = "write MJPEG frame";
            error = stopping || errno == EPIPE ? UVC_SUCCESS : UVC_ERROR_IO;
            break;
        }
        if (one) {
            break;
        }
    }

cleanup:
    if (error < 0) {
        uvc_perror(error, operation);
    }
    if (stream) {
        uvc_stream_close(stream);
    }
    if (handle) {
        uvc_close(handle);
    }
    if (device) {
        uvc_unref_device(device);
    }
    if (context) {
        uvc_exit(context);
    }
    return error < 0 ? EXIT_FAILURE : EXIT_SUCCESS;
}
