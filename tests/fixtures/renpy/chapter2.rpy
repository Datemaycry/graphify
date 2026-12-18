label chapter2_intro:
    jump finale  # trailing comment
    return

label shared_scene:
    call local_helper
    return

label dup_label:
    return

label finale:
    jump start
