/// Opening original articles and SEC filings in the browser.
///
/// Uses the operating system's own opener through `dart:io` (no plugin):
/// `rundll32 url.dll,FileProtocolHandler` on Windows, `open` on macOS and
/// `xdg-open` on Linux. Only absolute https URLs are accepted, and the URL is
/// passed as a single argument (never through a shell), so a crafted link
/// cannot run a command or open a local file. Elsewhere (mobile, web, tests)
/// the caller falls back to copying the link.
library;

import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

/// Whether [raw] is a link we are willing to hand to the OS.
bool isSafeWebLink(String? raw) {
  if (raw == null) return false;
  final uri = Uri.tryParse(raw.trim());
  return uri != null &&
      uri.isAbsolute &&
      uri.scheme == 'https' &&
      uri.host.isNotEmpty &&
      !raw.contains(RegExp(r'[\s"<>^|]'));
}

/// Test hook: replace to observe launches without starting a process.
@visibleForTesting
Future<bool> Function(String url)? debugLaunchOverride;

/// Asks the operating system to open [url] in the default browser. Returns
/// false on platforms where that isn't possible.
Future<bool> _launch(String url) async {
  if (debugLaunchOverride != null) return debugLaunchOverride!(url);
  if (kIsWeb) return false;
  try {
    if (Platform.isWindows) {
      await Process.start('rundll32', ['url.dll,FileProtocolHandler', url]);
    } else if (Platform.isMacOS) {
      await Process.start('open', [url]);
    } else if (Platform.isLinux) {
      await Process.start('xdg-open', [url]);
    } else {
      return false;
    }
    return true;
  } on Object {
    return false;
  }
}

/// Opens [url] in the browser, or copies it if that is not possible.
Future<void> openLink(BuildContext context, String url) async {
  final messenger = ScaffoldMessenger.maybeOf(context);
  if (isSafeWebLink(url) && await _launch(url)) return;
  await Clipboard.setData(ClipboardData(text: url));
  messenger?.showSnackBar(
    const SnackBar(content: Text('Link copied to clipboard')),
  );
}
