# jump ghost_comment
label start:
    "She said jump ghost_string"
    e "Then call ghost_dialogue"
    """
    jump ghost_triple
    """
    call local_helper
    call shared_scene from _call_shared_scene
    jump chapter2_intro
    jump expression dynamic_target
    jump missing_label
    jump dup_label
    jump .local_name
    call screen inventory_screen

label local_helper:
    # call ghost_comment_in_label
    return

label dup_label:
    return

init python:
    helper_value = 1
    jump ghost_python_block
