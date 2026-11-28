CC ?= cc
PYTHON ?= /usr/bin/python3
CPPFLAGS += $(shell pkg-config --cflags sqlite3)
CFLAGS ?= -O2 -g
CFLAGS += -std=c11 -Wall -Wextra -Werror -fPIC
LDFLAGS += -shared -Wl,-z,defs

FAULT_WRAPS = -Wl,--wrap=fallocate,--wrap=fallocate64,--wrap=fsync,--wrap=fdatasync \
	-Wl,--wrap=fcntl,--wrap=fcntl64,--wrap=munmap

.PHONY: all faults test clean
all: dirfd_vfs.so test_probe.so
faults: dirfd_vfs_faults.so

%.so: %.c
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $<

# Test-only: the unmodified VFS source linked with libc fault wrappers.
dirfd_vfs_faults.so: dirfd_vfs.c test_faults.c
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) $(FAULT_WRAPS) -o $@ dirfd_vfs.c test_faults.c

test: all faults
	$(PYTHON) -m unittest -v test_dirfd_vfs.py
	$(PYTHON) -m unittest -v test_dirfd_vfs_faults.py

clean:
	rm -f dirfd_vfs.so test_probe.so dirfd_vfs_faults.so
	rm -rf __pycache__
