/* Production sequence: verification is mandatory before protection/success. */
static int factory_write_verify(engine *e, target_snapshot *state, const mat_image *image)
{
    wchar_t hfuse[40], lfuse[40];
    uint8_t final_lock;
    const wchar_t *erase[] = {L"-e"};
    const wchar_t *write_memory[9];
    const wchar_t *protect[] = {L"-U", L"lock:w:0xEF:m"};
    const wchar_t *read_lock[] = {L"-U", L"lock:r:final_lock.bin:r"};
    stage(e, 30, L"Erasing Flash and EEPROM...");
    if (!run_backend(e, L"Chip erase: replacing application and EEPROM.", erase, 1)) return 0;
    swprintf(hfuse, 40, L"hfuse:w:0x%02X:m", image->hfuse);
    swprintf(lfuse, 40, L"lfuse:w:0x%02X:m", image->lfuse);
    write_memory[0] = L"-D";
    write_memory[1] = L"-U"; write_memory[2] = L"flash:w:expected_flash.bin:r";
    write_memory[3] = L"-U"; write_memory[4] = L"eeprom:w:expected_eeprom.bin:r";
    write_memory[5] = L"-U"; write_memory[6] = hfuse;
    write_memory[7] = L"-U"; write_memory[8] = lfuse;
    stage(e, 40, L"Writing Flash, EEPROM and fuses...");
    if (!run_backend(e, L"Writing full Flash/EEPROM, high fuse, then low fuse; verification enabled.", write_memory, 9)) return 0;
    stage(e, 75, L"Verify: reading back all Flash, EEPROM and fuses...");
    if (!snapshot(e, L"after", state) || !compare_image(e, state, image, 0) || stop_if_cancelled(e)) return 0;
    stage(e, 92, L"Verify passed. Applying boot protection...");
    if (!run_backend(e, L"Full readback passed. Applying protection EF last.", protect, 2)) return 0;
    stage(e, 98, L"Verify: checking final lock bits...");
    if (!run_backend(e, L"Reading final lock bits...", read_lock, 2) || !read_exact(e, L"final_lock.bin", &final_lock, 1)) return 0;
    if ((final_lock & 0x3fu) != 0x2fu) return fail(e, MAT_EXIT_VERIFY, "Final lock readback failed (expected implemented bits 2F)");
    return 1;
}
