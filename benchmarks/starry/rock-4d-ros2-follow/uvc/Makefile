UVCCFLAGS ?= $(shell pkg-config --cflags libuvc)
UVCLIBS ?= $(shell pkg-config --libs libuvc)

.PHONY: all clean
all: ../build/uvc_mjpeg

../build/uvc_mjpeg: uvc_mjpeg.c
	mkdir -p ../build
	$(CC) $(CPPFLAGS) $(CFLAGS) -O2 -std=c11 -Wall -Wextra -Werror $(UVCCFLAGS) $< $(LDFLAGS) $(UVCLIBS) -o $@

clean:
	rm -f ../build/uvc_mjpeg
