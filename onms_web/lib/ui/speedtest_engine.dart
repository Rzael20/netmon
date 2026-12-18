// Pengukuran speedtest memakai API browser (khusus web).
import 'dart:async';
import 'dart:js_interop';
import 'dart:math';
import 'dart:typed_data';

import 'package:web/web.dart' as web;

import '../core/api_client.dart';

const _warmup = Duration(seconds: 1); // detik pertama diabaikan

double _mbps(int bytes, int ms) => ms <= 0 ? 0 : bytes * 8 / (ms / 1000) / 1e6;

class SpeedtestEngine {
  SpeedtestEngine(this.token, this.csrf);
  final String token;
  final String csrf;
  bool cancelled = false;
  final _aborts = <web.AbortController>[];
  final _xhrs = <web.XMLHttpRequest>{};

  void cancel() {
    cancelled = true;
    for (final a in _aborts) {
      a.abort();
    }
    for (final x in _xhrs.toList()) {
      x.abort();
    }
  }

  void _check() {
    if (cancelled) throw Exception('Tes dibatalkan');
  }

  Future<web.Response> _get(String path, [web.AbortController? abort]) {
    final init = web.RequestInit(
      cache: 'no-store',
      credentials: 'include',
      headers: {'X-ST-Token': token}.jsify() as web.HeadersInit,
    );
    if (abort != null) init.signal = abort.signal;
    return web.window.fetch('$kApiBase$path'.toJS, init).toDart;
  }

  Future<(double ping, double jitter)> ping(int count) async {
    final times = <double>[];
    for (var i = 0; i <= count; i++) {
      _check();
      final watch = Stopwatch()..start();
      final r = await _get('/speedtest/ping');
      if (!r.ok) throw Exception('Ping ditolak server (${r.status})');
      if (i > 0) times.add(watch.elapsedMicroseconds / 1000); // request pertama membuka koneksi
      await Future<void>.delayed(const Duration(milliseconds: 50));
    }
    final avg = times.reduce((a, b) => a + b) / times.length;
    var sum = 0.0;
    for (var i = 1; i < times.length; i++) {
      sum += (times[i] - times[i - 1]).abs();
    }
    return (avg, times.length > 1 ? sum / (times.length - 1) : 0.0);
  }

  /// Menghitung byte selama [seconds]; [bytes] dibaca berkala.
  Future<double> _measure(int seconds, int Function() bytes, void Function(double) live) async {
    await Future<void>.delayed(_warmup);
    final start = bytes();
    final watch = Stopwatch()..start();
    final timer = Timer.periodic(const Duration(milliseconds: 300),
        (_) => live(_mbps(bytes() - start, watch.elapsedMilliseconds)));
    await Future<void>.delayed(Duration(seconds: seconds) - _warmup);
    timer.cancel();
    final total = bytes() - start;
    final result = _mbps(total, watch.elapsedMilliseconds);
    _check();
    if (total <= 0) throw Exception('Tidak ada data yang ditransfer');
    return result;
  }

  Future<double> download(int seconds, int streams, void Function(double) live) async {
    var bytes = 0;
    var stop = false;
    Future<void> worker(web.AbortController abort) async {
      try {
        final r = await _get('/speedtest/download', abort);
        if (!r.ok) return;
        final reader = r.body!.getReader() as web.ReadableStreamDefaultReader;
        while (!stop) {
          final chunk = await reader.read().toDart;
          if (chunk.done) break;
          bytes += (chunk.value as JSUint8Array).toDart.length;
        }
      } catch (_) {
        // dibatalkan saat waktu habis
      }
    }

    final jobs = <Future<void>>[];
    for (var i = 0; i < streams; i++) {
      final abort = web.AbortController();
      _aborts.add(abort);
      jobs.add(worker(abort));
    }
    try {
      return await _measure(seconds, () => bytes, live);
    } finally {
      stop = true;
      for (final a in _aborts) {
        a.abort();
      }
      await Future.wait(jobs);
    }
  }

  Future<double> upload(int seconds, int streams, void Function(double) live) async {
    final random = Random();
    final data = Uint8List(1024 * 1024);
    for (var i = 0; i < data.length; i++) {
      data[i] = random.nextInt(256);
    }
    final body = web.Blob(<JSAny>[data.toJS].toJS);
    var bytes = 0;
    var stop = false;

    Future<void> send() {
      final done = Completer<void>();
      final x = web.XMLHttpRequest();
      var last = 0;
      _xhrs.add(x);
      x.open('POST', '$kApiBase/speedtest/upload');
      x.withCredentials = true;
      x.setRequestHeader('X-ST-Token', token);
      x.setRequestHeader('X-CSRF-Token', csrf);
      x.setRequestHeader('Content-Type', 'application/octet-stream');
      x.upload.onprogress = ((web.ProgressEvent e) {
        bytes += e.loaded - last;
        last = e.loaded;
      }).toJS;
      x.onloadend = ((web.Event _) {
        if (x.status != 200) stop = true; // ditolak, terputus, atau dibatalkan
        _xhrs.remove(x);
        if (!done.isCompleted) done.complete();
      }).toJS;
      x.send(body);
      return done.future;
    }

    Future<void> worker() async {
      while (!stop && !cancelled) {
        await send();
      }
    }

    final jobs = [for (var i = 0; i < streams; i++) worker()];
    try {
      return await _measure(seconds, () => bytes, live);
    } finally {
      stop = true;
      for (final x in _xhrs.toList()) {
        x.abort();
      }
      await Future.wait(jobs);
    }
  }
}
