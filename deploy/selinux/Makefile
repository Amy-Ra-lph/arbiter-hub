MODULES := swtpm_systemd arbiter_hub
PP_FILES := $(MODULES:=.pp)

.PHONY: all clean

all: $(PP_FILES)

%.mod: %.te
	checkmodule -M -m -o $@ $<

%.pp: %.mod
	semodule_package -o $@ -m $<

clean:
	rm -f *.mod *.pp
