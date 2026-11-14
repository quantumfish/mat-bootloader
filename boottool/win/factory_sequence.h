/* Production sequence: verification is mandatory before protection/success. */
static int factory_write_verify(engine *e, target_snapshot *state, const mat_image *image)
{
    wchar_t hfuse[40], lfuse[40], efuse[40];
    const mat_mcu_profile *mcu = mat_find_mcu_profile(e->request->config.mcu);
    size_t operation_count = 0;
    uint8_t final_lock;
    const wchar_t *erase[] = {L"-e"};
    const wchar_t *write_memory[11];
    const wchar_t *protect[] = {L"-U", L"lock:w:0xEF:m"};
    const wchar_t *read_lock[] = {L"-U", L"lock:r:final_lock.bin:r"};
    if (!mcu) return fail(e, MAT_EXIT_CONFIG, "Unsupported selected MCU");
    stage(e, 30, L"Erasing Flash and EEPROM...");
    if (!run_backend(e, L"Chip erase: replacing application and EEPROM.", erase, 1)) return 0;
    swprintf(hfuse, 40, L"hfuse:w:0x%02X:m", image->hfuse);
    swprintf(lfuse, 40, L"lfuse:w:0x%02X:m", image->lfuse);
    swprintf(efuse, 40, L"efuse:w:0x%02X:m", image->efuse);
    write_memory[operation_count++] = L"-D";
    write_memory[operation_count++] = L"-U"; write_memory[operation_count++] = L"flash:w:expected_flash.bin:r";
    write_memory[operation_count++] = L"-U"; write_memory[operation_count++] = L"eeprom:w:expected_eeprom.bin:r";
    if (mcu->has_efuse) {
        write_memory[operation_count++] = L"-U"; write_memory[operation_count++] = efuse;
    }
    write_memory[operation_count++] = L"-U"; write_memory[operation_count++] = hfuse;
    write_memory[operation_count++] = L"-U"; write_memory[operation_count++] = lfuse;
    stage(e, 40, L"Writing Flash, EEPROM and fuses...");
    if (!run_backend(e, L"Writing full Flash/EEPROM, supported extended fuse, high fuse, then low fuse; verification enabled.", write_memory, operation_count)) return 0;
    stage(e, 75, L"Verify: reading back all Flash, EEPROM and fuses...");
    if (!snapshot(e, L"after", state) || !compare_image(e, state, image, 0) || stop_if_cancelled(e)) return 0;
    stage(e, 92, L"Verify passed. Applying boot protection...");
    if (!run_backend(e, L"Full readback passed. Applying protection EF last.", protect, 2)) return 0;
    stage(e, 98, L"Verify: checking final lock bits...");
    if (!run_backend(e, L"Reading final lock bits...", read_lock, 2) || !read_exact(e, L"final_lock.bin", &final_lock, 1)) return 0;
    if ((final_lock & 0x3fu) != 0x2fu) return fail(e, MAT_EXIT_VERIFY, "Final lock readback failed (expected implemented bits 2F)");
    return 1;
}
