/* Exact factory readback comparison, used by the transaction and its tests. */
static int compare_image(engine *e, const target_snapshot *state, const mat_image *image, int compare_lock)
{
    unsigned i;
    char message[512];
    const mat_mcu_profile *mcu = mat_find_mcu_profile(e->request->config.mcu);
    if (!mcu || image->flash_bytes != mcu->flash_bytes || image->flash_bytes > sizeof(state->flash) ||
        image->eeprom_bytes != mcu->eeprom_bytes || image->eeprom_bytes > sizeof(state->eeprom))
        return fail(e, MAT_EXIT_VERIFY, "Invalid expected target memory geometry");
    for (i = 0; i < image->flash_bytes; ++i) if (state->flash[i] != image->flash[i]) {
        snprintf(message, sizeof(message), "Flash verification failed at byte 0x%04X (including factory stub and boot section)", i);
        return fail(e, MAT_EXIT_VERIFY, message);
    }
    for (i = 0; i < image->eeprom_bytes; ++i) if (state->eeprom[i] != image->eeprom[i]) {
        snprintf(message, sizeof(message), "EEPROM verification failed at byte 0x%03X (including erased FF cells)", i);
        return fail(e, MAT_EXIT_VERIFY, message);
    }
    if (state->lfuse != image->lfuse || state->hfuse != image->hfuse)
        return fail(e, MAT_EXIT_VERIFY, "Fuse readback differs from derived values; check actual board clock and power");
    if (mcu->has_efuse && ((state->efuse ^ image->efuse) & mcu->efuse_mask))
        return fail(e, MAT_EXIT_VERIFY, "Extended fuse readback differs from derived values (implemented bits)");
    if (compare_lock && (state->lock & 0x3fu) != 0x2fu)
        return fail(e, MAT_EXIT_VERIFY, "Lock bits differ from requested EF (implemented-bit comparison expected 2F)");
    return 1;
}

