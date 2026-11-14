/* Production complete preflight/readback, also exercised by offline tests. */
static int snapshot(engine *e, const wchar_t *prefix, target_snapshot *state)
{
    static const wchar_t *const memories[] = { L"signature", L"flash", L"eeprom", L"lfuse", L"hfuse", L"lock" };
    const mat_mcu_profile *mcu = mat_find_mcu_profile(e->request->config.mcu);
    wchar_t specifications[7][128], filenames[7][80], message[256];
    const wchar_t *arguments[14];
    unsigned i, count;
    if (!mcu || mcu->flash_bytes > sizeof(state->flash) || mcu->eeprom_bytes > sizeof(state->eeprom))
        return fail(e, MAT_EXIT_CONFIG, "Unsupported target memory geometry");
    /* Deterministic unused capacity makes the legacy programmer's repeated
     * whole-snapshot comparison independent of allocation contents. */
    memset(state, 0, sizeof(*state));
    state->efuse = 0xffu;
    count = mcu->has_efuse ? 7u : 6u;
    for (i = 0; i < count; ++i) {
        const wchar_t *memory = i < 6u ? memories[i] : L"efuse";
        swprintf(filenames[i], 80, L"%ls_%ls.bin", prefix, memory);
        swprintf(specifications[i], 128, L"%ls:r:%ls:r", memory, filenames[i]);
        arguments[2u * i] = L"-U"; arguments[2u * i + 1u] = specifications[i];
    }
    swprintf(message, 256, L"Reading signature, all %u Flash bytes, all %u EEPROM bytes and fuse/lock bytes...",
             mcu->flash_bytes, mcu->eeprom_bytes);
    if (!run_backend(e, message, arguments, count * 2u)) return 0;
    if (!read_exact(e, filenames[0], state->signature, 3) ||
        !read_exact(e, filenames[1], state->flash, mcu->flash_bytes) ||
        !read_exact(e, filenames[2], state->eeprom, mcu->eeprom_bytes) ||
        !read_exact(e, filenames[3], &state->lfuse, 1) ||
        !read_exact(e, filenames[4], &state->hfuse, 1) ||
        !read_exact(e, filenames[5], &state->lock, 1) ||
        (mcu->has_efuse && !read_exact(e, filenames[6], &state->efuse, 1))) return 0;
    if (memcmp(state->signature, mcu->signature, sizeof(state->signature))) {
        char mismatch[256];
        snprintf(mismatch, sizeof(mismatch), "Device signature does not match selected %s (expected %02X %02X %02X); override is forbidden",
                 mcu->name, mcu->signature[0], mcu->signature[1], mcu->signature[2]);
        return fail(e, MAT_EXIT_PREFLIGHT, mismatch);
    }
    return 1;
}
