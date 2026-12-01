# Managed Presence Beacon: build the app bundle and its installer package.
#
#   make              unsigned app bundle in build/root
#   make pkg          unsigned pkg in build/
#   make sign pkg     signed, with SIGNING_IDENTITY_APP / SIGNING_IDENTITY_PKG set
#   make notarize     with NOTARIZATION_PROFILE set
#
# Signing happens in the internal build; nothing here carries an identity. A .env file
# beside this Makefile can set the variables.

-include .env
export

VERSION := $(or $(VERSION),$(shell date '+%Y.%m.%d.%H%M'))
# 2026.10.12.1342 shows as 2026.10.12 (1342) in Finder and the About box.
MARKETING_VERSION := $(shell echo $(VERSION) | sed 's/\.[^.]*$$//')
BUILD_NUMBER := $(shell echo $(VERSION) | sed 's/.*\.//')

BUILD_DIR = build
ROOT = $(BUILD_DIR)/root
APP = $(ROOT)/Applications/Utilities/Managed Presence Beacon.app
SWIFT_OUT = $(shell swift build -c release --arch arm64 --show-bin-path 2>/dev/null)
# Record the SDK the binaries are linked against. SwiftPM writes the deployment target as
# the SDK version, and AppKit then keeps the pre-macOS 26 window chrome (a title bar and a
# small tab strip) instead of the toolbar tabs the other Managed apps show.
SDK_VERSION := $(shell xcrun --show-sdk-version)
DEPLOYMENT_TARGET = 14.0
ICON_DIR = resources/ManagedPresenceBeacon.icon
ICON_NAME = ManagedPresenceBeacon
ACTOOL_OUT = $(BUILD_DIR)/actool
PKG_ID = com.github.computerpulse
PKG = $(BUILD_DIR)/ComputerPulse-$(VERSION).pkg

.PHONY: all swift app verify-payload sign pkg notarize test clean

all: app

test:
	swift test --arch arm64

swift:
	@mkdir -p $(BUILD_DIR)
	@cp Sources/core/BuildVersion.swift $(BUILD_DIR)/BuildVersion.swift.orig
	@sed -i '' 's/value = ".*"/value = "$(VERSION)"/' Sources/core/BuildVersion.swift
	swift build -c release --arch arm64; status=$$?; \
		cp $(BUILD_DIR)/BuildVersion.swift.orig Sources/core/BuildVersion.swift; exit $$status

$(ACTOOL_OUT)/Assets.car: $(ICON_DIR)/icon.json
	@mkdir -p $(ACTOOL_OUT)
	xcrun actool --compile $(ACTOOL_OUT) --platform macosx --minimum-deployment-target 14.0 \
		--app-icon $(ICON_NAME) --output-partial-info-plist $(ACTOOL_OUT)/partial-info.plist \
		--warnings --errors $(ICON_DIR) > /dev/null

app: swift $(ACTOOL_OUT)/Assets.car
	@rm -rf "$(APP)"
	@mkdir -p "$(APP)/Contents/MacOS" "$(APP)/Contents/Resources" "$(APP)/Contents/Library/LaunchDaemons"
	@rm -f $(ROOT)/Library/LaunchDaemons/com.github.computerpulse.plist \
		$(ROOT)/Library/LaunchDaemons/com.github.computerpulse.helper.plist
	cp "$(SWIFT_OUT)/managedpresencebeacon" "$(APP)/Contents/MacOS/managedpresencebeacon"
	@for bin in "$(APP)/Contents/MacOS/"*; do \
		vtool -set-build-version macos $(DEPLOYMENT_TARGET) $(SDK_VERSION) -replace -output "$$bin.stamped" "$$bin" && \
		mv "$$bin.stamped" "$$bin" && chmod 755 "$$bin" && codesign --force --sign - "$$bin" 2>/dev/null; \
	done
	sed -e 's/{{MARKETING_VERSION}}/$(MARKETING_VERSION)/g' -e 's/{{BUILD_NUMBER}}/$(BUILD_NUMBER)/g' \
		packaging/resources/Info.plist.template > "$(APP)/Contents/Info.plist"
	cp $(ACTOOL_OUT)/Assets.car $(ACTOOL_OUT)/$(ICON_NAME).icns "$(APP)/Contents/Resources/"
	cp packaging/LaunchDaemons/com.github.computerpulse*.plist "$(APP)/Contents/Library/LaunchDaemons/"
	@echo "Built $(APP) $(VERSION)"

verify-payload:
	@set -e; set -- "$(APP)/Contents/MacOS/"*; \
		expected="$(APP)/Contents/MacOS/managedpresencebeacon"; \
		test "$$#" -eq 1 && test "$$1" = "$$expected" && test -x "$$expected" && test ! -L "$$expected" || \
			{ echo "Expected one executable in Managed Presence Beacon.app" >&2; exit 1; }; \
		test "$$(/usr/bin/lipo -archs "$$expected")" = arm64; \
		test "$$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$(APP)/Contents/Info.plist")" = managedpresencebeacon; \
		for label in com.github.computerpulse com.github.computerpulse.helper; do \
			plist="$(APP)/Contents/Library/LaunchDaemons/$$label.plist"; \
			case "$$label" in *.helper) role=--helper ;; *) role=run ;; esac; \
			test "$$(/usr/libexec/PlistBuddy -c 'Print :Label' "$$plist")" = "$$label"; \
			test "$$(/usr/libexec/PlistBuddy -c 'Print :BundleProgram' "$$plist")" = Contents/MacOS/managedpresencebeacon; \
			test "$$(/usr/libexec/PlistBuddy -c 'Print :ProgramArguments:0' "$$plist")" = managedpresencebeacon; \
			test "$$(/usr/libexec/PlistBuddy -c 'Print :ProgramArguments:1' "$$plist")" = "$$role"; \
		done

# Signing the app seals the executable used by all three roles.
sign: verify-payload
	@test -n "$(SIGNING_IDENTITY_APP)" || { echo "Set SIGNING_IDENTITY_APP"; exit 1; }
	codesign --force --options runtime --timestamp --sign "$(SIGNING_IDENTITY_APP)" "$(APP)"

pkg: verify-payload
	pkgbuild --analyze --root $(ROOT) $(BUILD_DIR)/component.plist
	/usr/libexec/PlistBuddy -c "Set :0:BundleIsRelocatable false" $(BUILD_DIR)/component.plist 2>/dev/null || \
		/usr/libexec/PlistBuddy -c "Add :0:BundleIsRelocatable bool false" $(BUILD_DIR)/component.plist
	/usr/libexec/PlistBuddy -c "Set :0:BundleIsVersionChecked false" $(BUILD_DIR)/component.plist
	pkgbuild --root $(ROOT) --component-plist $(BUILD_DIR)/component.plist --identifier $(PKG_ID) \
		--version $(VERSION) --scripts packaging/scripts $(PKG)
	@if [ -n "$(SIGNING_IDENTITY_PKG)" ]; then \
		productsign --sign "$(SIGNING_IDENTITY_PKG)" --timestamp $(PKG) $(PKG).signed && mv $(PKG).signed $(PKG); \
	fi
	@echo "Built $(PKG)"

notarize:
	@test -n "$(NOTARIZATION_PROFILE)" || { echo "Set NOTARIZATION_PROFILE"; exit 1; }
	xcrun notarytool submit $(PKG) --keychain-profile "$(NOTARIZATION_PROFILE)" --wait
	xcrun stapler staple $(PKG)

clean:
	rm -rf $(BUILD_DIR) .build
