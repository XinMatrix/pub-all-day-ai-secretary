#include <jni.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include "c-api.h"

typedef struct {
    const SherpaOnnxVoiceActivityDetector *vad;
    const SherpaOnnxKeywordSpotter *kws;
    const SherpaOnnxOnlineStream *stream;
    int quiet, active, age;
} Gate;

static void release(Gate *g) {
    if (!g) return;
    if (g->stream) SherpaOnnxDestroyOnlineStream(g->stream);
    if (g->kws) SherpaOnnxDestroyKeywordSpotter(g->kws);
    if (g->vad) SherpaOnnxDestroyVoiceActivityDetector(g->vad);
    free(g);
}

JNIEXPORT jlong JNICALL Java_top_xinmatrix_secretarylab_LocalVoice_create(
        JNIEnv *env, jclass type, jstring folder) {
    Gate *g = calloc(1, sizeof(Gate));
    if (!g) return 0;
    const char *base = (*env)->GetStringUTFChars(env, folder, NULL);
    if (!base) { free(g); return 0; }
    char paths[6][1024];
    const char *files[] = {"silero_vad.onnx","encoder.onnx","decoder.onnx","joiner.onnx","tokens.txt","keywords.txt"};
    for (int i=0; i<6; ++i) snprintf(paths[i], sizeof(paths[i]), "%s/%s", base, files[i]);
    (*env)->ReleaseStringUTFChars(env, folder, base);
    SherpaOnnxVadModelConfig v = {0};
    v.sample_rate=16000;
    v.num_threads=1;
    v.provider="cpu";
    v.silero_vad.model=paths[0];
    v.silero_vad.threshold=0.36f;
    v.silero_vad.min_silence_duration=0.26f;
    v.silero_vad.min_speech_duration=0.08f;
    v.silero_vad.max_speech_duration=25;
    v.silero_vad.window_size=512;
    g->vad=SherpaOnnxCreateVoiceActivityDetector(&v, 35.0f);
    if (!g->vad) { release(g); return 0; }
    SherpaOnnxKeywordSpotterConfig k = {0};
    k.feat_config.sample_rate=16000;
    k.feat_config.feature_dim=80;
    k.model_config.transducer.encoder=paths[1];
    k.model_config.transducer.decoder=paths[2];
    k.model_config.transducer.joiner=paths[3];
    k.model_config.tokens=paths[4];
    k.model_config.num_threads=1;
    k.model_config.provider="cpu";
    k.keywords_file=paths[5];
    k.max_active_paths=4;
    k.num_trailing_blanks=1;
    k.keywords_score=1.0f;
    k.keywords_threshold=0.25f;
    g->kws=SherpaOnnxCreateKeywordSpotter(&k);
    if (g->kws) g->stream=SherpaOnnxCreateKeywordStream(g->kws);
    if (!g->stream) { release(g); return 0; }
    return (jlong)(intptr_t)g;
}

// Return bits for speech and a fresh keyword. Reset at utterance boundaries.
JNIEXPORT jint JNICALL Java_top_xinmatrix_secretarylab_LocalVoice_feed(
        JNIEnv *env, jclass type, jlong handle, jbyteArray input) {
    Gate *g=(Gate *)(intptr_t)handle;
    if (!g || (*env)->GetArrayLength(env,input)!=3200) return -1;
    int16_t pcm[1600];
    float samples[1600];
    (*env)->GetByteArrayRegion(env,input,0,3200,(jbyte *)pcm);
    if ((*env)->ExceptionCheck(env)) return -1;
    for (int i=0;i<1600;i++) samples[i]=pcm[i]/32768.f;
    SherpaOnnxVoiceActivityDetectorAcceptWaveform(g->vad,samples,1600);
    int speech=SherpaOnnxVoiceActivityDetectorDetected(g->vad);
    while (!SherpaOnnxVoiceActivityDetectorEmpty(g->vad))
        SherpaOnnxVoiceActivityDetectorPop(g->vad);
    if (speech) {g->quiet=0; g->active=1;}
    else if (g->quiet<100) g->quiet++;
    int hit=0;
    SherpaOnnxOnlineStreamAcceptWaveform(g->stream,16000,samples,1600);
    while (SherpaOnnxIsKeywordStreamReady(g->kws,g->stream)) {
        SherpaOnnxDecodeKeywordStream(g->kws,g->stream);
        const SherpaOnnxKeywordResult *r=SherpaOnnxGetKeywordResult(g->kws,g->stream);
        if (r && r->keyword && r->keyword[0]) hit=1;
        if (r) SherpaOnnxDestroyKeywordResult(r);
    }
    if (++g->age>=600 || hit || (g->active && g->quiet>=5)) {
        SherpaOnnxResetKeywordStream(g->kws,g->stream);
        g->active=0;
        g->age=0;
    }
    return (speech ? 1 : 0) | (hit ? 2 : 0);
}

JNIEXPORT void JNICALL Java_top_xinmatrix_secretarylab_LocalVoice_destroy(
        JNIEnv *env,jclass type,jlong handle) {
    release((Gate *)(intptr_t)handle);
}
