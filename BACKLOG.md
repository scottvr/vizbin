# Backlog

Ideas and plans for vizbin. Items are ticked where they stand, with the version that
shipped them, and never moved. Details of shipped work are in [CHANGELOG.md](CHANGELOG.md).

## Next

- [ ] **`poke`: edit a copy, then see what changed.** The visual metaphor run backwards: change
      bytes in a copy of the file, open it in the program that made it, and see what is
      visibly different. For when you have few samples but the program still runs.
  - [ ] By offset: `poke FILE --offset X --set 00 -o COPY`, plus typed values (`f32`, `u16`, ...).
        Always writes a copy, keeps the length, and prints each byte's old and new value.
  - [ ] By picture: choose a pixel or a block (16x16, say) in a given mode and width.
  - [ ] By paint: edit the rendered image, then write the changed pixels back to a copy. Only
        where a colour maps back to exact bytes (`gray`, `raw-rgb`); other modes can only pick a region.
  - [ ] Experiments: a numbered set of variants with a log, or halving a region to find the byte that matters.
  - [ ] Warn when an edit breaks a checksum or lands inside a compressed stream; offer to repair it.
- [ ] `chunks --format kaitai`: turn a walked chunk tree into a `.ksy` skeleton.
- [x] Chunk-aware `diff`: compare two files chunk by chunk, so an inserted chunk shows as one addition: `diff --chunks` (unreleased)

## Regions and structure

- [x] Say where the record stride shifts or changes: `strides` (0.8.0)
- [x] Tell float arrays from compressed data in `profile` (0.8.0)
- [x] Find compressed streams without knowing the offset: `inflate FILE` (0.8.1)
- [x] Read protobuf without its schema: `protobuf` (unreleased)
- [x] Say what a file and its chunks are, H.264 and H.265 video included: `filetype` (unreleased)
- [ ] Walk the units inside an H.264 or H.265 stream.
- [ ] `checksum`: read only what `--range` needs, instead of trying whole-file ranges on huge files.
- [ ] `--offset`/`--length` for `find`.
- [ ] Try other compressors: LZMA, bzip2, LZ4, plain LZ77 variants, RLE.
- [ ] Speed up `strides` on large files (about 11 seconds per MB of random data).
- [ ] Recognise narrow-range `float32` data, such as values all close to a million.
- [ ] Residual coverage: after finding structure, say which bytes are still unexplained.
- [ ] Recursion: split a file into regions, then run `profile` and `infer` on each.
- [ ] Region boundaries finer than `profile`'s block size.

## Viewing

- [x] Window a render around a pattern: `render --find` (0.5.0)
- [x] List every match of a pattern: `find` (0.7.0)
- [ ] Pagination, for terminal output and for splitting one huge render into numbered images.

## Parking lot

- [ ] Interactive viewer: move a cursor over the picture and `inspect` that spot live.
