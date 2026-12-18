import 'dart:js_interop';
import 'dart:js_interop_unsafe';
import 'dart:typed_data';

import 'package:web/web.dart' as web;

const _mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

/// Mengunduh [url] (pakai cookie sesi) lalu menyimpannya. Mengembalikan false bila dibatalkan.
Future<bool> downloadXlsx(Uri url, String fileName) async {
  final res = await web.window
      .fetch(url.toString().toJS, web.RequestInit(credentials: 'same-origin'))
      .toDart;
  if (!res.ok) throw 'Server menolak (HTTP ${res.status})';
  final bytes = (await res.arrayBuffer().toDart).toDart.asUint8List();
  final blob = web.Blob([bytes.toJS].toJS, web.BlobPropertyBag(type: _mime));

  // Dialog "Save as" (Chrome/Edge, hanya di https atau localhost)
  if (globalContext.has('showSaveFilePicker')) {
    try {
      final opts = {
        'suggestedName': fileName,
        'types': [
          {'description': 'Excel', 'accept': {_mime: ['.xlsx']}}
        ],
      }.jsify();
      final handle = await globalContext
          .callMethod<JSPromise<JSObject>>('showSaveFilePicker'.toJS, opts)
          .toDart;
      final w = await handle.callMethod<JSPromise<JSObject>>('createWritable'.toJS).toDart;
      await w.callMethod<JSPromise>('write'.toJS, blob).toDart;
      await w.callMethod<JSPromise>('close'.toJS).toDart;
      return true;
    } catch (e) {
      if ('$e'.contains('AbortError')) return false;   // pengguna menekan Cancel
      rethrow;
    }
  }

  // Cadangan: unduh biasa ke folder Downloads dengan nama yang dipilih
  final a = web.document.createElement('a') as web.HTMLAnchorElement;
  a.href = web.URL.createObjectURL(blob);
  a.download = fileName;
  a.click();
  return true;
}