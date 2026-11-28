CC ?= cc
PYTHON ?= python3.12
CPPFLAGS += $(shell pkg-config --cflags sqlite3)
CFLAGS ?= -O2 -g
CFLAGS += -std=c11 -Wall -Wextra -Werror -fPIC
LDFLAGS += -shared -Wl,-z,defs

FAULT_WRAPS = -Wl,--wrap=fallocate,--wrap=fallocate64,--wrap=fsync,--wrap=fdatasync \
	-Wl,--wrap=fcntl,--wrap=fcntl64,--wrap=munmap

.PHONY: all faults check-python test clean
all: dirfd_vfs.so test_probe.so
faults: dirfd_vfs_faults.so

%.so: %.c
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) -o $@ $<

# Test-only: the unmodified VFS source linked with libc fault wrappers.
dirfd_vfs_faults.so: dirfd_vfs.c test_faults.c
	$(CC) $(CPPFLAGS) $(CFLAGS) $(LDFLAGS) $(FAULT_WRAPS) -o $@ dirfd_vfs.c test_faults.c

check-python:
	$(PYTHON) -c 'import pathlib, sqlite3, sys; expected = tuple(map(int, pathlib.Path("../../.python-version").read_text().strip().split("."))); sys.version_info[:2] == expected or sys.exit("Native tests require the Python version in .python-version"); not sys.flags.optimize or sys.exit("Native tests must run without Python optimization"); all(hasattr(sqlite3.Connection, name) for name in ("enable_load_extension", "load_extension")) or sys.exit("Native tests require SQLite extension loading"); connection = sqlite3.connect(":memory:"); connection.enable_load_extension(True); connection.enable_load_extension(False); connection.close()'

test: check-python all faults
	SYNAI_REQUIRE_DIRFD_VFS=1 $(PYTHON) -m unittest -v test_dirfd_vfs.py
	SYNAI_REQUIRE_DIRFD_VFS=1 $(PYTHON) -m unittest -v test_dirfd_vfs_faults.py

clean:
	rm -f dirfd_vfs.so test_probe.so dirfd_vfs_faults.so
	rm -rf __pycache__
