/* Exact factory readback comparison, used by the transaction and its tests. */
static int compare_image(engine *e, const target_snapshot *state, const mat_image *image, int compare_lock)
{
    unsigned i;
    char message[512];
    for (i = 0; i < MAT_FLASH_BYTES; ++i) if (state->flash[i] != image->flash[i]) {
        snprintf(message, sizeof(message), "Flash verification failed at byte 0x%04X (including factory stub and boot section)", i);
        return fail(e, MAT_EXIT_VERIFY, message);
    }
    for (i = 0; i < MAT_EEPROM_BYTES; ++i) if (state->eeprom[i] != image->eeprom[i]) {
        snprintf(message, sizeof(message), "EEPROM verification failed at byte 0x%03X (including erased FF cells)", i);
        return fail(e, MAT_EXIT_VERIFY, message);
    }
    if (state->lfuse != image->lfuse || state->hfuse != image->hfuse)
        return fail(e, MAT_EXIT_VERIFY, "Fuse readback differs from derived values; check actual board clock and power");
    if (compare_lock && (state->lock & 0x3fu) != 0x2fu)
        return fail(e, MAT_EXIT_VERIFY, "Lock bits differ from requested EF (implemented-bit comparison expected 2F)");
    return 1;
}

