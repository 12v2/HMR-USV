// Decode trusted tevy GLB files after checking their pinned digests in the packer.
// Use the existing meshopt and Basis Universal decoders, no runtime network.
const fs=require('node:fs'),path=require('node:path');
const dir=path.resolve(process.argv[2]);
const md=require(path.join(dir,'meshopt_decoder.js')),basis=require(path.join(dir,'basis_transcoder.js'));
(async()=>{
 const lib=await basis({wasmBinary:fs.readFileSync(path.join(dir,'basis_transcoder.wasm'))});
 lib.initializeBasis();await md.ready;
 for(const f of process.argv.slice(3)){
 const src=fs.readFileSync(f),len=src.readUInt32LE(12),doc=JSON.parse(src.subarray(20,20+len)),bin=src.subarray(28+len);
 const chunks=doc.bufferViews.map((v,i)=>{
    let c=v.extensions?.EXT_meshopt_compression;
    if(!c)return bin.subarray(v.byteOffset||0,(v.byteOffset||0)+v.byteLength);
    let raw=Buffer.alloc(c.count*c.byteStride);
    md.decodeGltfBuffer(raw,c.count,c.byteStride,bin.subarray(c.byteOffset||0,(c.byteOffset||0)+c.byteLength),c.mode,c.filter);
    fs.writeFileSync(f+'.part'+i,raw);
    return raw;
 });
 for(const i of doc.textures.keys()){
    const index=doc.textures[i].extensions.KHR_texture_basisu.source;
    const file=new lib.KTX2File(new Uint8Array(chunks[doc.images[index].bufferView]));
    if(!file.isValid()||!file.startTranscoding())throw Error(f+' invalid material');
    // Basis transcode target 6 = BC7 RGBA, copy authored mip chain in source row order.
    const level0=Math.max(0,Math.ceil(Math.log2(Math.max(file.getWidth(),file.getHeight())/2048)));
    const header=Buffer.alloc(12);
    header.writeUInt32LE(file.getWidth()>>level0);
    header.writeUInt32LE(file.getHeight()>>level0,4);
    header.writeUInt32LE(file.getLevels()-level0,8);
    const data=[header];
    for(let l=level0;l<file.getLevels();l++){
        const pixels=Buffer.alloc(file.getImageTranscodedSizeInBytes(l,0,0,6));
        if(!file.transcodeImage(pixels,l,0,0,6,0,-1,-1))throw Error('BC7 transcode');
        data.push(pixels);
    }
    fs.writeFileSync(f+'.bc7-'+i,Buffer.concat(data));file.close();file.delete();
 }
 console.log(path.basename(f));
 }
})().catch(e=>{console.error(e);process.exitCode=1});
