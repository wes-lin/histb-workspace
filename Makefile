# MV200 / Linux 6.12 system selection. The vendor SDK Makefile stays separate.
WORKSPACE_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
SDK_ROOT := $(shell python3 "$(WORKSPACE_ROOT)/scripts/workspace.py" path sdk)
export HISTB_WORKSPACE_ROOT := $(WORKSPACE_ROOT)
export HISTB_SDK_ROOT := $(SDK_ROOT)

# Two configuration layers, lowest precedence first:
#   build.config      Kconfig output written by `make menuconfig` (CFG_* keys)
#   build.config.mk   hand-written Make variables (SYSTEMS=, OUTPUTS=, ...)
# Command-line variables override both.  Neither file is required: without a
# menuconfig run every default below reproduces the pre-menu behaviour.
MENUCONFIG_CONFIG ?= $(WORKSPACE_ROOT)/build.config
CONFIG ?= $(WORKSPACE_ROOT)/build.config.mk
HAS_MENU := $(if $(wildcard $(MENUCONFIG_CONFIG)),1,0)
-include $(MENUCONFIG_CONFIG)
-include $(CONFIG)

ifneq ($(HAS_MENU),1)
SYSTEMS ?= debian hisielec emuelec
OUTPUTS ?= partitions disk
else
# Empty selections are kept empty so the mismatch is reported instead of
# silently expanding to "build everything".
SYSTEMS ?= $(strip \
  $(if $(filter y,$(CFG_SYSTEM_DEBIAN)),debian) \
  $(if $(filter y,$(CFG_SYSTEM_HISIELEC)),hisielec) \
  $(if $(filter y,$(CFG_SYSTEM_EMUELEC)),emuelec))
OUTPUTS ?= $(strip \
  $(if $(filter y,$(CFG_OUTPUT_PARTITIONS)),partitions) \
  $(if $(filter y,$(CFG_OUTPUT_DISK)),disk) \
  $(if $(filter y,$(CFG_OUTPUT_ROOTFS)),rootfs))
endif

JOBS ?= $(if $(CFG_BUILD_JOBS),$(CFG_BUILD_JOBS),4)
WORK_ROOT ?= $(if $(CFG_BUILD_WORK_ROOT),$(CFG_BUILD_WORK_ROOT),$(WORKSPACE_ROOT))

REUSE_SDK ?= $(if $(filter y,$(CFG_BUILD_REUSE_SDK)),1,0)
REUSE_KODI ?= $(if $(filter y,$(CFG_BUILD_REUSE_KODI)),1,0)
REUSE_EMUELEC ?= $(if $(filter y,$(CFG_BUILD_REUSE_EMUELEC)),1,0)
REBUILD_BASE ?= $(if $(filter y,$(CFG_BUILD_REBUILD_BASE)),1,0)

# Debian system layer
DEBIAN_SLIM ?= $(if $(filter 1,$(HAS_MENU)),$(if $(filter y,$(CFG_DEBIAN_SLIM)),1,0),1)
DEBIAN_RTL8188FU ?= $(if $(filter y,$(CFG_DEBIAN_RTL8188FU)),1,0)
DEBIAN_SIZE_MIB ?= $(if $(filter y,$(CFG_DEBIAN_SIZE_FIXED)),$(if $(CFG_DEBIAN_SIZE_MIB),$(CFG_DEBIAN_SIZE_MIB),1024),auto)
DEBIAN_ROOT_PASSWORD_FILE ?= $(CFG_DEBIAN_ROOT_PASSWORD_FILE)

DEBIAN_EXTRA_PACKAGES ?= $(strip \
  $(if $(filter y,$(CFG_DEBIAN_EXTRA_DEBUG)),gdb strace ltrace tcpdump htop pciutils usbutils) \
  $(if $(filter y,$(CFG_DEBIAN_EXTRA_SAMBA)),samba-common-bin cifs-utils smbclient) \
  $(if $(filter y,$(CFG_DEBIAN_EXTRA_NFS)),nfs-common) \
  $(if $(filter y,$(CFG_DEBIAN_EXTRA_FONTS)),fonts-noto-cjk) \
  $(if $(filter y,$(CFG_DEBIAN_EXTRA_DOCKER)),docker.io))
# EmuELEC layer
EMUELEC_SKIP_ALSA ?= $(if $(filter y,$(CFG_EMUELEC_SKIP_ALSA)),1,0)
EMUELEC_TF_PACKAGE ?= $(if $(filter 1,$(HAS_MENU)),$(if $(filter y,$(CFG_EMUELEC_TF_PACKAGE)),1,0),1)
# ROMs travel inside the USB/TF disk image only.  An empty value means "use
# <work root>/roms.tar.gz or roms.tar.xz when present", including when
# menuconfig wrote an empty CFG_EMUELEC_ROMS_TAR; the literal "none" disables
# the payload without moving the archive.  $(strip ...) keeps a stray leading
# space out of the path.  The packager lets GNU tar detect the compression.
EMUELEC_ROMS_TAR ?= $(strip $(if $(CFG_EMUELEC_ROMS_TAR),$(CFG_EMUELEC_ROMS_TAR),\
                     $(if $(wildcard $(WORK_ROOT)/roms.tar.gz),$(WORK_ROOT)/roms.tar.gz,\
                     $(if $(wildcard $(WORK_ROOT)/roms.tar.xz),$(WORK_ROOT)/roms.tar.xz,))))
ifneq ($(strip $(EMUELEC_ROMS_TAR)),)
  ifneq ($(strip $(EMUELEC_ROMS_TAR)),none)
    ifeq ($(filter disk,$(OUTPUTS)),)
      EMUELEC_ROMS_TAR :=
    endif
  else
    EMUELEC_ROMS_TAR :=
  endif
endif


# HisiELEC layer.  Before menuconfig existed the image was always slimmed and
# the base image always 1024 MiB, so both defaults reproduce that behaviour.
HISIELEC_SLIM ?= $(if $(filter 1,$(HAS_MENU)),$(if $(filter y,$(CFG_HISIELEC_SLIM)),1,0),1)
HISIELEC_BASE_SIZE_MIB ?= $(strip $(if $(filter 1,$(HAS_MENU)),$(if $(CFG_HISIELEC_BASE_SIZE_MIB),$(CFG_HISIELEC_BASE_SIZE_MIB),1024),1024))

SYSTEM_TARGETS := sdk runtime sdlpal revc nfs3 debian-base debian kodi hisielec-base hisielec emuelec
EXPLICIT_SYSTEMS := $(filter $(SYSTEM_TARGETS),$(MAKECMDGOALS))
SELECTED_SYSTEMS := $(if $(EXPLICIT_SYSTEMS),$(EXPLICIT_SYSTEMS),$(SYSTEMS))

BUILD_FLAGS := --work-root "$(WORK_ROOT)" --jobs "$(JOBS)" --outputs $(OUTPUTS)
BUILD_FLAGS += --debian-slim=$(DEBIAN_SLIM) --debian-rtl8188fu=$(DEBIAN_RTL8188FU)
BUILD_FLAGS += --debian-size-mib "$(DEBIAN_SIZE_MIB)"
BUILD_FLAGS += --emuelec-skip-alsa=$(EMUELEC_SKIP_ALSA) --emuelec-tf-package=$(EMUELEC_TF_PACKAGE)
ifneq ($(strip $(EMUELEC_ROMS_TAR)),)
BUILD_FLAGS += --emuelec-roms-tar "$(EMUELEC_ROMS_TAR)"
endif
BUILD_FLAGS += --hisielec-slim=$(HISIELEC_SLIM) --hisielec-base-size-mib "$(HISIELEC_BASE_SIZE_MIB)"
ifneq ($(strip $(DEBIAN_ROOT_PASSWORD_FILE)),)
BUILD_FLAGS += --debian-root-password-file "$(DEBIAN_ROOT_PASSWORD_FILE)"
endif
ifneq ($(strip $(DEBIAN_EXTRA_PACKAGES)),)
BUILD_FLAGS += --debian-extra-packages $(DEBIAN_EXTRA_PACKAGES)
endif
ifeq ($(REUSE_SDK),1)
BUILD_FLAGS += --reuse-sdk
endif
ifeq ($(REUSE_KODI),1)
BUILD_FLAGS += --reuse-kodi
endif
ifeq ($(REUSE_EMUELEC),1)
BUILD_FLAGS += --reuse-emuelec
endif
ifeq ($(REBUILD_BASE),1)
BUILD_FLAGS += --rebuild-base
endif

#-------------------------------------------------------------------------------
# Kconfig menu (build selection only; platform settings stay in cfg.mak)
#-------------------------------------------------------------------------------
KCONFIG_SRC := $(SDK_ROOT)/tools/linux/kconfig
KCONFIG_OUT := $(SDK_ROOT)/out/tools/linux/kconfig
HIMCONF := $(KCONFIG_OUT)/himconf
HICONF := $(KCONFIG_OUT)/hiconf
KCONFIG_FILE := configs/Kconfig

.DEFAULT_GOAL := build
.PHONY: build all plan help _build $(SYSTEM_TARGETS) \
        menuconfig defconfig oldconfig savedefconfig clean-config

# A shared prerequisite makes `make debian emuelec` invoke the DAG once,
# including when make itself is run with -j.
build all $(SYSTEM_TARGETS): _build
_build:
	@test -n "$(strip $(SELECTED_SYSTEMS))" || { \
	  echo "No system selected: set SYSTEMS=... or run 'make menuconfig'" >&2; exit 1; }
	@test -n "$(strip $(OUTPUTS))" || { \
	  echo "No image output selected: set OUTPUTS=... or run 'make menuconfig'" >&2; exit 1; }
	bash "$(WORKSPACE_ROOT)/build.sh" $(SELECTED_SYSTEMS) $(BUILD_FLAGS)

plan:
	@test -n "$(strip $(SELECTED_SYSTEMS))" || { \
	  echo "No system selected: set SYSTEMS=... or run 'make menuconfig'" >&2; exit 1; }
	bash "$(WORKSPACE_ROOT)/build.sh" $(SELECTED_SYSTEMS) $(BUILD_FLAGS) --plan

$(HIMCONF) $(HICONF):
	$(MAKE) -C $(KCONFIG_SRC) O=$(KCONFIG_OUT)

# Interactive terminal menu.  Writes build.config next to the SDK Makefiles.
menuconfig: $(HIMCONF)
	cd "$(WORKSPACE_ROOT)" && SDK_CFGFILE=build.config $(HIMCONF) $(KCONFIG_FILE)
	@echo "Wrote $(MENUCONFIG_CONFIG)"
	@echo "Inspect with 'make -f Makefile.systems plan'."

# Non-interactive: regenerate build.config from the Kconfig defaults.
defconfig: $(HICONF)
	cd "$(WORKSPACE_ROOT)" && SDK_CFGFILE=build.config $(HICONF) -D /dev/null $(KCONFIG_FILE)
	@echo "Wrote $(MENUCONFIG_CONFIG) with defaults"

# Non-interactive: keep current choices, fill in symbols added since last run.
oldconfig: $(HICONF)
	cd "$(WORKSPACE_ROOT)" && SDK_CFGFILE=build.config $(HICONF) -o $(KCONFIG_FILE) < /dev/null
	@echo "Updated $(MENUCONFIG_CONFIG)"

clean-config:
	rm -f "$(MENUCONFIG_CONFIG)"

help:
	@printf '%s\n' \
	  'Build selection (menuconfig writes build.config at the workspace root):' \
	  '  make menuconfig          interactive Kconfig menu' \
	  '  make defconfig           write defaults without a terminal' \
	  '  make oldconfig           add new symbols to build.config' \
	  '  make clean-config        delete build.config' \
	  '' \
	  'Build:' \
	  '  make plan SYSTEMS="debian emuelec" OUTPUTS="partitions disk"' \
	  '  make debian emuelec JOBS=8' \
	  '  make SYSTEMS=hisielec OUTPUTS=disk REUSE_SDK=1 REUSE_KODI=1' \
	  '' \
	  'Layers, lowest precedence first: build.config < build.config.mk < command line' \
	  'OUTPUTS: partitions=eMMC package; disk=one USB/TF image; rootfs=raw filesystem only' \
	  'Platform settings (kernel, bootloader, drivers) are NOT here: use the vendor' \
	  '  make menuconfig  in the SDK root, which edits cfg.mak.'
