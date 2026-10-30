-- MANUAL ONLY. Requires control row and dedicated writer login first.
-- Installing while an old sync is active is forbidden. No business rows changed.
DELIMITER $$
CREATE TRIGGER eva_xmp_job_insert_gate BEFORE INSERT ON xc_jobs FOR EACH ROW
BEGIN
 IF NOT EXISTS (SELECT 1 FROM eva_xmp_control.xmp_sync_control WHERE resource='xmp-sync'
   AND enabled=1 AND writer_login=SUBSTRING_INDEX(USER(),'@',1)
   AND holder_id=@eva_xmp_holder AND fencing_token=@eva_xmp_fence
   AND lease_until>UTC_TIMESTAMP(6)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='EVA_XMP_SERVICE_REQUIRED: use the designated metadata broker';
 END IF;
END$$
CREATE TRIGGER eva_xmp_job_update_gate BEFORE UPDATE ON xc_jobs FOR EACH ROW
BEGIN
 IF NOT EXISTS (SELECT 1 FROM eva_xmp_control.xmp_sync_control WHERE resource='xmp-sync'
   AND enabled=1 AND writer_login=SUBSTRING_INDEX(USER(),'@',1)
   AND holder_id=@eva_xmp_holder AND fencing_token=@eva_xmp_fence
   AND lease_until>UTC_TIMESTAMP(6)) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='EVA_XMP_LEASE_LOST: no unfenced task update';
 END IF;
END$$
DELIMITER ;
