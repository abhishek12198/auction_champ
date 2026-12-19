odoo.define('auction_module.PlayerPhotoCropWidget', function (require) {
    'use strict';

    var basicFields = require('web.basic_fields');
    var fieldRegistry = require('web.field_registry');
    var utils = require('web.utils');
    var core = require('web.core');
    var _t = core._t;

    /**
     * Stock image look + Cropper.js before save.
     *
     * Options (node ``options``):
     *   aspect_ratio  — default 0.8 (4:5 player portrait); use 1 for logos
     *   crop_width    — output canvas width (default 900)
     *   crop_height   — output canvas height (default 1125)
     *
     * Usage::
     *   <field name="photo" widget="player_photo_crop"/>
     *   <field name="logo" widget="player_photo_crop"
     *          options="{'aspect_ratio': 1, 'crop_width': 800, 'crop_height': 800}"/>
     *
     * Do NOT set ``className`` on the widget prototype — Widget would replace
     * the template's ``o_field_image`` class and break avatar layout.
     */
    var PlayerPhotoCropWidget = basicFields.FieldBinaryImage.extend({

        _cropAspectRatio: function () {
            var ratio = this.nodeOptions && this.nodeOptions.aspect_ratio;
            if (ratio === undefined || ratio === null || ratio === false) {
                return 4 / 5;
            }
            ratio = parseFloat(ratio);
            return isNaN(ratio) || ratio <= 0 ? (4 / 5) : ratio;
        },

        _cropOutputSize: function () {
            var w = parseInt(
                (this.nodeOptions && this.nodeOptions.crop_width) || 900, 10
            );
            var h = parseInt(
                (this.nodeOptions && this.nodeOptions.crop_height) || 1125, 10
            );
            if (!w || w < 64) {
                w = 900;
            }
            if (!h || h < 64) {
                h = 1125;
            }
            return {width: w, height: h};
        },

        /**
         * @override
         */
        on_file_change: function (e) {
            var self = this;
            var fileNode = e.target;
            if (!(this.useFileAPI && fileNode.files && fileNode.files.length)) {
                return this._super.apply(this, arguments);
            }
            var file = fileNode.files[0];
            if (file.size > this.max_upload_size) {
                var msg = _t('The selected file exceed the maximum file size of %s.');
                this.displayNotification({
                    title: _t('File upload'),
                    message: _.str.sprintf(msg, utils.human_size(this.max_upload_size)),
                    type: 'danger',
                });
                fileNode.value = '';
                return false;
            }
            if (!file.type || file.type.indexOf('image/') !== 0) {
                return this._super.apply(this, arguments);
            }

            // Keep the existing avatar visible while the cropper loads.
            this.$('.o_form_binary_progress').hide();
            this.$('button').show();

            this._openCropper(file).then(function (result) {
                fileNode.value = '';
                if (!result) {
                    return;
                }
                self.on_file_uploaded(
                    result.size,
                    result.name,
                    'image/jpeg',
                    result.base64
                );
            }).catch(function () {
                utils.getDataURLFromFile(file).then(function (data) {
                    data = data.split(',')[1];
                    self.on_file_uploaded(file.size, file.name, file.type, data);
                    fileNode.value = '';
                });
            });
            return false;
        },

        destroy: function () {
            var resolve = this._cropResolve;
            this._cropResolve = null;
            this._teardownCropper();
            if (resolve) {
                resolve(null);
            }
            return this._super.apply(this, arguments);
        },

        _ensureCropperLib: function () {
            if (window.AcLazyLib && window.AcLazyLib.cropper) {
                return window.AcLazyLib.cropper();
            }
            return Promise.reject(new Error('AcLazyLib.cropper missing'));
        },

        _openCropper: function (file) {
            var self = this;
            return this._ensureCropperLib().then(function (Cropper) {
                if (!Cropper) {
                    return Promise.reject(new Error('Cropper not available'));
                }
                return new Promise(function (resolve) {
                    self._cropResolve = resolve;
                    self._pendingCropFile = file;
                    var reader = new FileReader();
                    reader.onload = function (ev) {
                        self._mountCropModal(Cropper, ev.target.result);
                    };
                    reader.onerror = function () {
                        resolve(null);
                    };
                    reader.readAsDataURL(file);
                });
            });
        },

        _mountCropModal: function (Cropper, dataUrl) {
            var self = this;
            this._teardownCropper();

            var aspect = this._cropAspectRatio();
            var isSquare = Math.abs(aspect - 1) < 0.02;
            var hint = isSquare
                ? 'Drag to reposition · scroll to zoom · frame the logo in a square.'
                : 'Drag to reposition · scroll to zoom · frame the face for a clean portrait.';
            var title = isSquare ? 'Adjust Logo' : 'Adjust Photo';

            var $overlay = $(
                '<div class="ac-photo-crop-overlay" role="presentation">' +
                  '<div class="ac-photo-crop-dialog" role="dialog" aria-modal="true" aria-label="' + title + '">' +
                    '<div class="ac-photo-crop-head">' +
                      '<span class="ac-photo-crop-title">' + title + '</span>' +
                      '<button type="button" class="ac-photo-crop-x" data-ac-crop="cancel" aria-label="Cancel">&#215;</button>' +
                    '</div>' +
                    '<p class="ac-photo-crop-hint">' + hint + '</p>' +
                    '<div class="ac-photo-crop-stage"><img class="ac-photo-crop-img" alt="Crop preview"/></div>' +
                    '<div class="ac-photo-crop-tools">' +
                      '<button type="button" class="ac-photo-crop-tool" data-ac-crop="rot-l" title="Rotate left">&#8634;</button>' +
                      '<button type="button" class="ac-photo-crop-tool" data-ac-crop="rot-r" title="Rotate right">&#8635;</button>' +
                      '<button type="button" class="ac-photo-crop-tool" data-ac-crop="zoom-out" title="Zoom out">&#8722;</button>' +
                      '<button type="button" class="ac-photo-crop-tool" data-ac-crop="zoom-in" title="Zoom in">&#43;</button>' +
                    '</div>' +
                    '<div class="ac-photo-crop-actions">' +
                      '<button type="button" class="btn btn-secondary ac-photo-crop-btn" data-ac-crop="cancel">Cancel</button>' +
                      '<button type="button" class="btn btn-primary ac-photo-crop-btn" data-ac-crop="apply">Upload</button>' +
                    '</div>' +
                  '</div>' +
                '</div>'
            );

            this.$cropOverlay = $overlay;
            $('body').append($overlay);
            document.body.style.overflow = 'hidden';

            var img = $overlay.find('.ac-photo-crop-img')[0];
            img.onload = function () {
                if (!self.$cropOverlay) {
                    return;
                }
                self._cropper = new Cropper(img, {
                    aspectRatio: aspect,
                    viewMode: 1,
                    autoCropArea: 1,
                    dragMode: 'move',
                    background: false,
                    responsive: true,
                    movable: true,
                    zoomable: true,
                    rotatable: true,
                    scalable: false,
                    minContainerHeight: 280,
                });
            };
            img.src = dataUrl;

            $overlay.on('click.acPhotoCrop', function (ev) {
                if (ev.target === $overlay[0]) {
                    self._cancelCrop();
                }
            });
            $overlay.on('click.acPhotoCrop', '[data-ac-crop]', function (ev) {
                ev.preventDefault();
                var action = $(ev.currentTarget).data('ac-crop');
                if (action === 'cancel') {
                    self._cancelCrop();
                } else if (action === 'apply') {
                    self._applyCrop();
                } else if (action === 'rot-l' && self._cropper) {
                    self._cropper.rotate(-90);
                } else if (action === 'rot-r' && self._cropper) {
                    self._cropper.rotate(90);
                } else if (action === 'zoom-in' && self._cropper) {
                    self._cropper.zoom(0.1);
                } else if (action === 'zoom-out' && self._cropper) {
                    self._cropper.zoom(-0.1);
                }
            });
        },

        _applyCrop: function () {
            var self = this;
            if (!this._cropper) {
                this._cancelCrop();
                return;
            }
            var size = this._cropOutputSize();
            var canvas = this._cropper.getCroppedCanvas({
                width: size.width,
                height: size.height,
                imageSmoothingEnabled: true,
                imageSmoothingQuality: 'high',
            });
            if (!canvas) {
                this._cancelCrop();
                return;
            }
            canvas.toBlob(function (blob) {
                if (!blob) {
                    self._cancelCrop();
                    return;
                }
                var reader = new FileReader();
                reader.onload = function (ev) {
                    var dataUrl = ev.target.result || '';
                    var base64 = dataUrl.indexOf(',') >= 0 ? dataUrl.split(',')[1] : dataUrl;
                    var srcName = (self._pendingCropFile && self._pendingCropFile.name) || 'photo.jpg';
                    var base = srcName.replace(/\.[^.]+$/, '') || 'photo';
                    var resolve = self._cropResolve;
                    self._cropResolve = null;
                    self._teardownCropper();
                    if (resolve) {
                        resolve({
                            size: blob.size,
                            name: base + '.jpg',
                            base64: base64,
                        });
                    }
                };
                reader.onerror = function () {
                    self._cancelCrop();
                };
                reader.readAsDataURL(blob);
            }, 'image/jpeg', 0.92);
        },

        _cancelCrop: function () {
            var resolve = this._cropResolve;
            this._cropResolve = null;
            this._teardownCropper();
            if (resolve) {
                resolve(null);
            }
        },

        _teardownCropper: function () {
            if (this._cropper) {
                try {
                    this._cropper.destroy();
                } catch (e) { /* ignore */ }
                this._cropper = null;
            }
            if (this.$cropOverlay) {
                this.$cropOverlay.off('.acPhotoCrop');
                this.$cropOverlay.remove();
                this.$cropOverlay = null;
            }
            document.body.style.overflow = '';
            this._pendingCropFile = null;
        },
    });

    fieldRegistry.add('player_photo_crop', PlayerPhotoCropWidget);
    return PlayerPhotoCropWidget;
});
