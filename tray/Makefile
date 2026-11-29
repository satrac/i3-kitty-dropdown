CC ?= cc
CFLAGS ?= -std=c99 -O2 -Wall -Wextra
LDLIBS ?= -lX11

all: i3-kitty-dropdown-tray

i3-kitty-dropdown-tray: i3-kitty-dropdown-tray.c
	$(CC) $(CFLAGS) -o $@ $< $(LDLIBS)

clean:
	rm -f i3-kitty-dropdown-tray

.PHONY: all clean
