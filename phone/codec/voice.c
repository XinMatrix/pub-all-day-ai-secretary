#include <jni.h>
#include <stdint.h>
#include <opus.h>

// Separate, fixed-rate BLE codec. The original phone uplink below stays unchanged.
JNIEXPORT jlong JNICALL Java_top_xinmatrix_secretarylab_HeadsetCodec_open(
        JNIEnv *env, jclass type, jboolean playback) {
    int err;
    if (!playback) return (jlong)(intptr_t)opus_decoder_create(16000, 1, &err);
    OpusEncoder *enc = opus_encoder_create(16000, 1, OPUS_APPLICATION_VOIP, &err);
    if (!enc) return 0;
    if (opus_encoder_ctl(enc, OPUS_SET_BITRATE(24000)) ||
        opus_encoder_ctl(enc, OPUS_SET_VBR(0)) ||
        opus_encoder_ctl(enc, OPUS_SET_DTX(0)) ||
        opus_encoder_ctl(enc, OPUS_SET_COMPLEXITY(3))) {
        opus_encoder_destroy(enc);
        return 0;
    }
    return (jlong)(intptr_t)enc;
}

JNIEXPORT jboolean JNICALL Java_top_xinmatrix_secretarylab_HeadsetCodec_frame(
        JNIEnv *env, jclass type, jlong handle, jboolean playback, jbyteArray opus, jbyteArray pcm, jint at) {
    if (!handle || !pcm || !opus || (*env)->GetArrayLength(env, opus) != 60 ||
        at < 0 || at > (*env)->GetArrayLength(env, pcm)-640) return JNI_FALSE;
    int16_t audio[320];
    unsigned char packet[60];
    if (playback) {
        (*env)->GetByteArrayRegion(env, pcm, at, 640, (jbyte *)audio);
        if (opus_encode((OpusEncoder *)(intptr_t)handle, audio, 320, packet, 60) != 60) return JNI_FALSE;
        (*env)->SetByteArrayRegion(env, opus, 0, 60, (jbyte *)packet);
    } else {
        (*env)->GetByteArrayRegion(env, opus, 0, 60, (jbyte *)packet);
        if (opus_decode((OpusDecoder *)(intptr_t)handle, packet, 60, audio, 320, 0) != 320) return JNI_FALSE;
        (*env)->SetByteArrayRegion(env, pcm, at, 640, (jbyte *)audio);
    }
    return JNI_TRUE;
}

JNIEXPORT void JNICALL Java_top_xinmatrix_secretarylab_HeadsetCodec_release(
        JNIEnv *env, jclass type, jlong dec, jlong enc) {
    if (dec) opus_decoder_destroy((OpusDecoder *)(intptr_t)dec);
    if (enc) opus_encoder_destroy((OpusEncoder *)(intptr_t)enc);
}

// One encoder per microphone session. 100 ms = five 20 ms mono packets.
JNIEXPORT jlong JNICALL Java_top_xinmatrix_secretarylab_VoiceCodec_create(
        JNIEnv *env, jclass type) {
    int status;
    OpusEncoder *enc = opus_encoder_create(16000, 1, OPUS_APPLICATION_VOIP, &status);
    if (!enc) return 0;
    if (opus_encoder_ctl(enc, OPUS_SET_BITRATE(24000)) != OPUS_OK ||
        opus_encoder_ctl(enc, OPUS_SET_COMPLEXITY(5)) != OPUS_OK ||
        opus_encoder_ctl(enc, OPUS_SET_VBR_CONSTRAINT(1)) != OPUS_OK ||
        opus_encoder_ctl(enc, OPUS_SET_DTX(1)) != OPUS_OK) {
        opus_encoder_destroy(enc);
        return 0;
    }
    return (jlong)(intptr_t)enc;
}

JNIEXPORT jint JNICALL Java_top_xinmatrix_secretarylab_VoiceCodec_encode(
        JNIEnv *env, jclass type, jlong handle, jbyteArray pcm, jbyteArray dest) {
    OpusEncoder *enc = (OpusEncoder *)(intptr_t)handle;
    if (!enc || !pcm || !dest || (*env)->GetArrayLength(env, pcm) != 3200 ||
        (*env)->GetArrayLength(env, dest) < 1280) return -1;

    // Android ABIs and the captured PCM stream are little endian.
    opus_int16 samples[1600];
    unsigned char out[5 + 5 * 255];
    (*env)->GetByteArrayRegion(env, pcm, 0, sizeof samples, (jbyte *)samples);
    if ((*env)->ExceptionCheck(env)) return -1;
    int offset = 5;
    for (int i = 0; i < 5; i++) {
        int n = opus_encode(enc, samples + i * 320, 320, out + offset, 255);
        if (n < 1 || n > 255) return -1;
        out[i] = (unsigned char)n;
        offset += n;
    }
    (*env)->SetByteArrayRegion(env, dest, 0, offset, (jbyte *)out);
    return offset;
}

JNIEXPORT void JNICALL Java_top_xinmatrix_secretarylab_VoiceCodec_destroy(
        JNIEnv *env, jclass type, jlong handle) {
    if (handle) opus_encoder_destroy((OpusEncoder *)(intptr_t)handle);
}
